/*
 * libtwig — client side of QNX-Twig. Linked into real-time applications.
 *
 * Real-time contract of the per-cycle path (twig_cycle_begin/_end, twig_get,
 * twig_metric): no blocking kernel calls, no allocation, bounded work. The
 * common case of twig_cycle_begin() is one atomic load. Kernel calls happen
 * only when a telemetry window closes (one MsgSendPulse(), which never blocks
 * waiting for twigd, plus clock reads), and when a cycle misses its deadline
 * (one TraceEvent() user string event for the QNX kernel trace, twig/trace.h).
 */
#include <twig/twig.h>

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>
#include <sys/trace.h>
#include <twig/trace.h>   /* after <sys/trace.h>: TWIG_HAVE_KTRACE */
#include <time.h>
#include <unistd.h>

/* Heartbeat age that means "twigd is gone": derived at run time from the
 * tick twigd publishes (50 missed ticks), never below 100 ms. */
static uint64_t stale_ns(const twig_table_t *tab)
{
    uint64_t ns = (uint64_t)tab->tick_us * 1000ull * 50ull;
    return ns < 100000000ull ? 100000000ull : ns;
}
#define TWIG_SNAP_RETRIES 4

/* The marker codes must be QNX user event codes. The range comes from the
 * SDP's own <sys/trace.h> (its values are not stated in the QNX docs). */
#if TWIG_HAVE_KTRACE
_Static_assert(TWIG_TRACE_FIRST >= _NTO_TRACE_USERFIRST && TWIG_TRACE_LAST <= _NTO_TRACE_USERLAST,
               "twig trace event codes must be in the QNX user event range");
#endif

struct twig {
    int                 coid;
    int                 slot;
    const twig_table_t *tab;
    twig_slot_t        *sl;
    uint32_t            nflags;
    int32_t             idx[TWIG_MAX_APP_FLAGS];
    int64_t             values[TWIG_MAX_APP_FLAGS];
    int64_t             defs[TWIG_MAX_APP_FLAGS];
    uint32_t            last_seq;
    uint32_t            gen;
    uint32_t            guard_misses;
    uint64_t            budget_ns;
    uint32_t            window_cycles;
    uint64_t            cps;
    uint64_t            t0;
    twig_window_t       w;
    uint32_t            next_id;
    uint32_t            since_change;
    int                 orphaned;
    int                 pending_change;
    uint32_t            pulses_dropped;     /* EAGAIN: kernel pulse pool busy */
    char                app[TWIG_KEY_MAX];  /* for the kernel-trace marker    */
};

/* -------------------------------------------------------------- helpers -- */

uint64_t twig_now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

/* Log-linear buckets: 4 per octave from 512 ns to ~16.7 ms; bucket 0 is
 * "< 512 ns" and the last bucket is overflow. Relative error <= 25 %. */
unsigned twig_hist_bucket(uint64_t ns)
{
    if (ns < 512) return 0;
    unsigned msb = 63u - (unsigned)__builtin_clzll(ns);
    unsigned sub = (unsigned)(ns >> (msb - 2)) & 3u;
    unsigned b = 1u + (msb - 9u) * 4u + sub;
    return b > TWIG_HIST_BUCKETS - 1 ? TWIG_HIST_BUCKETS - 1 : b;
}

uint64_t twig_hist_upper_ns(unsigned b)
{
    if (b == 0) return 512;
    if (b >= TWIG_HIST_BUCKETS - 1) return UINT64_MAX;
    unsigned msb = 9u + (b - 1u) / 4u, sub = (b - 1u) % 4u;
    return (uint64_t)(5u + sub) << (msb - 2u);
}

uint64_t twig_hist_quantile_ns(const uint32_t *hist, uint64_t count, double q)
{
    if (count == 0) return 0;
    uint64_t rank = (uint64_t)(q * (double)count);
    if ((double)rank < q * (double)count) rank++;
    if (rank == 0) rank = 1;
    uint64_t acc = 0;
    for (unsigned b = 0; b < TWIG_HIST_BUCKETS; b++) {
        acc += hist[b];
        if (acc >= rank) return twig_hist_upper_ns(b);
    }
    return twig_hist_upper_ns(TWIG_HIST_BUCKETS - 1);
}

int twig_value_valid(const twig_decl_t *d, int64_t v)
{
    switch (d->type) {
    case TWIG_BOOL: return v == 0 || v == 1;
    case TWIG_INT:  return v >= d->min && v <= d->max;
    case TWIG_ENUM: return v >= 0 && v < d->nvariants;
    default:        return 0;
    }
}

static uint64_t cycles_to_ns(uint64_t cyc, uint64_t cps)
{
    return (cyc / cps) * 1000000000ull + ((cyc % cps) * 1000000000ull) / cps;
}

static int current_priority(void)
{
    struct sched_param p;
    int policy;
    if (pthread_getschedparam(pthread_self(), &policy, &p) != 0) return 10;
    return p.sched_priority;
}

/* ----------------------------------------------------- control plane ---- */

int twig_connect(const char *name)
{
    if (!name) name = getenv("TWIG_NAME");
    if (!name || !*name) name = TWIG_DEFAULT_NAME;
    return name_open(name, 0);
}

int twig_command(int coid, const twig_msg_cmd_t *cmd, twig_reply_cmd_t *rep)
{
    memset(rep, 0, sizeof *rep);
    if (MsgSend(coid, cmd, sizeof *cmd, rep, sizeof *rep) == -1) return -1;
    if (rep->status != 0) { errno = rep->status; return -1; }
    return 0;
}

/* ---------------------------------------------------------- snapshot ---- */

/* Seqlock read of this app's flags. Bounded: gives up after a few attempts
 * and keeps the previous values until the next safe point. */
static int snapshot(twig_t *t, uint32_t seq_hint)
{
    for (int i = 0; i < TWIG_SNAP_RETRIES; i++) {
        uint32_t s1 = i ? atomic_load_explicit(&((twig_table_t *)t->tab)->seq,
                                               memory_order_acquire)
                        : seq_hint;
        if (s1 & 1u) continue;
        int64_t v[TWIG_MAX_APP_FLAGS];
        for (uint32_t j = 0; j < t->nflags; j++) v[j] = t->tab->flags[t->idx[j]].value;
        uint32_t gen = t->tab->gen, gm = t->tab->clients[t->slot].guard_misses;
        atomic_thread_fence(memory_order_acquire);
        uint32_t s2 = atomic_load_explicit(&((twig_table_t *)t->tab)->seq,
                                           memory_order_relaxed);
        if (s1 != s2) continue;
        t->last_seq = s1;
        t->guard_misses = gm;
        if (gen == t->gen) return 0;
        memcpy(t->values, v, sizeof(int64_t) * t->nflags);
        t->gen = gen;
        return 1;
    }
    return -1;
}

/* -------------------------------------------------------- telemetry ---- */

static void window_reset(twig_t *t)
{
    memset(&t->w, 0, sizeof t->w);
    t->w.gen = t->gen;
    t->w.since_change = t->since_change;
}

static void orphan(twig_t *t)
{
    if (t->orphaned) return;
    t->orphaned = 1;
    memcpy(t->values, t->defs, sizeof(int64_t) * t->nflags);
    t->pending_change = 1;
}

static void publish(twig_t *t, int code)
{
    if (t->w.cycles == 0 || t->orphaned) { window_reset(t); return; }

    t->w.id = t->next_id;
    t->w.t_end_ns = twig_now_ns();
    twig_window_t *dst = &t->sl->ring[t->next_id % TWIG_RING];
    uint32_t s = atomic_load_explicit(&dst->seq, memory_order_relaxed);
    atomic_store_explicit(&dst->seq, s + 1u, memory_order_relaxed);
    atomic_thread_fence(memory_order_release);
    const size_t off = offsetof(twig_window_t, id);
    memcpy((char *)dst + off, (const char *)&t->w + off, sizeof t->w - off);
    atomic_store_explicit(&dst->seq, s + 2u, memory_order_release);
    t->next_id++;
    atomic_store_explicit(&t->sl->head, t->next_id, memory_order_release);

    /* Non-blocking notification. EAGAIN only means the pulse could not be
     * queued right now: the window is already in shared memory and twigd
     * drains every ring on its tick, so it is late, not lost. Any other
     * failure means the connection to twigd is gone. */
    if (MsgSendPulse(t->coid, current_priority(), code, t->slot) == -1) {
        if (errno == EAGAIN) t->pulses_dropped++;
        else orphan(t);
    } else {
        uint64_t hb = atomic_load_explicit(&((twig_table_t *)t->tab)->heartbeat_ns,
                                           memory_order_relaxed);
        if (t->w.t_end_ns > hb && t->w.t_end_ns - hb > stale_ns(t->tab)) orphan(t);
    }
    window_reset(t);
}

/* Kernel-trace marker for a missed deadline (twig/trace.h). Called only on
 * the miss path, by the loop thread itself, so the trace shows the loop as
 * the running thread when the marker is written. TraceEvent() does not block;
 * its result is ignored: with no tracelogger running nothing is recorded. */
static void trace_miss(const twig_t *t, uint64_t ns)
{
#if TWIG_HAVE_KTRACE
    char s[TWIG_TRACE_STR_MAX];
    snprintf(s, sizeof s, TWIG_TRACE_FMT_MISS, t->app, t->next_id, t->w.cycles, t->w.gen,
             (unsigned long long)ns, (unsigned long long)t->budget_ns, current_priority());
    (void)TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, TWIG_TRACE_MISS, s);
#else
    (void)t; (void)ns;
#endif
}

/* ------------------------------------------------------------ per-cycle -- */

int twig_cycle_begin(twig_t *t)
{
    int changed = 0;
    if (t->pending_change) { changed = 1; t->pending_change = 0; }
    if (!t->orphaned) {
        uint32_t s = atomic_load_explicit(&((twig_table_t *)t->tab)->seq,
                                          memory_order_acquire);
        if (s != t->last_seq && snapshot(t, s) == 1) {
            publish(t, TWIG_PULSE_WINDOW);   /* windows are variant-pure */
            t->since_change = 0;
            t->w.since_change = 0;
            t->w.gen = t->gen;
            changed = 1;
        }
    }
    if (t->w.cycles == 0) t->w.t_start_ns = twig_now_ns();
    t->t0 = ClockCycles();
    return changed;
}

void twig_cycle_end(twig_t *t)
{
    uint64_t ns = cycles_to_ns(ClockCycles() - t->t0, t->cps);
    twig_window_t *w = &t->w;
    w->cycles++;
    w->sum_ns += ns;
    if (ns > w->max_ns) w->max_ns = ns;
    w->hist[twig_hist_bucket(ns)]++;
    t->since_change++;
    if (ns > t->budget_ns) {
        trace_miss(t, ns);
        if (w->misses++ == 0) w->first_miss_ns = twig_now_ns();
        if (t->guard_misses && w->misses >= t->guard_misses) {
            w->breach = 1;
            publish(t, TWIG_PULSE_BREACH);
            return;
        }
    }
    if (w->cycles >= t->window_cycles) publish(t, TWIG_PULSE_WINDOW);
}

void twig_metric(twig_t *t, double v)
{
    t->w.metric_sum += v;
    t->w.metric_sumsq += v * v;
    t->w.metric_n++;
}

int64_t twig_get(const twig_t *t, unsigned i)
{
    return i < t->nflags ? t->values[i] : 0;
}

int      twig_orphaned(const twig_t *t)   { return t->orphaned; }
uint32_t twig_published_generation(const twig_t *t)
{
    atomic_thread_fence(memory_order_acquire);
    return ((const volatile twig_table_t *)t->tab)->gen;
}
uint32_t twig_generation(const twig_t *t) { return t->gen; }

/* ------------------------------------------------------------ lifecycle -- */

static void *map_shm(const char *name, size_t size, int writable)
{
    int fd = shm_open(name, writable ? O_RDWR : O_RDONLY, 0);
    if (fd == -1) return NULL;
    void *p = mmap(NULL, size, writable ? PROT_READ | PROT_WRITE : PROT_READ,
                   MAP_SHARED, fd, 0);
    close(fd);
    return p == MAP_FAILED ? NULL : p;
}

twig_t *twig_open(const twig_app_t *app)
{
    if (!app || !app->app || app->nflags > TWIG_MAX_APP_FLAGS ||
        app->period_ns == 0 || app->budget_ns == 0 || app->window_cycles == 0) {
        errno = EINVAL;
        return NULL;
    }
    twig_t *t = calloc(1, sizeof *t);
    if (!t) return NULL;

    const char *name = getenv("TWIG_NAME");
    if (!name || !*name) name = TWIG_DEFAULT_NAME;
    t->coid = name_open(name, 0);
    if (t->coid == -1) { free(t); return NULL; }

    twig_msg_register_t m;
    memset(&m, 0, sizeof m);
    m.hdr.type = TWIG_MSG_REGISTER;
    m.proto = TWIG_PROTO;
    snprintf(m.app, sizeof m.app, "%s", app->app);
    m.period_ns = app->period_ns;
    m.budget_ns = app->budget_ns;
    m.window_cycles = app->window_cycles;
    m.nflags = app->nflags;
    memcpy(m.decl, app->flags, sizeof(twig_decl_t) * app->nflags);

    twig_reply_register_t r;
    memset(&r, 0, sizeof r);
    if (MsgSend(t->coid, &m, sizeof m, &r, sizeof r) == -1 || r.status != 0) {
        int e = r.status ? r.status : errno;
        if (r.reason[0]) fprintf(stderr, "twig: register rejected: %s\n", r.reason);
        name_close(t->coid);
        free(t);
        errno = e;
        return NULL;
    }

    char shm[64];
    snprintf(shm, sizeof shm, "/%s", name);
    t->tab = map_shm(shm, sizeof(twig_table_t), 0);
    snprintf(shm, sizeof shm, "/%s.s%d", name, r.slot);
    t->sl = map_shm(shm, sizeof(twig_slot_t), 1);
    if (!t->tab || !t->sl || t->tab->magic != TWIG_TABLE_MAGIC ||
        t->sl->magic != TWIG_SLOT_MAGIC) {
        int e = errno ? errno : EPROTO;
        twig_close(t);
        errno = e;
        return NULL;
    }

    t->slot = r.slot;
    t->nflags = app->nflags;
    for (uint32_t i = 0; i < app->nflags; i++) {
        t->idx[i] = r.index[i];
        t->defs[i] = t->values[i] = app->flags[i].def;
    }
    t->budget_ns = app->budget_ns;
    snprintf(t->app, sizeof t->app, "%s", app->app);
    t->window_cycles = app->window_cycles;
    t->cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    t->gen = UINT32_MAX;                       /* force first snapshot */
    t->last_seq = UINT32_MAX;
    for (int i = 0; i < 1000; i++) {
        uint32_t s = atomic_load_explicit(&((twig_table_t *)t->tab)->seq,
                                          memory_order_acquire);
        if (snapshot(t, s) >= 0) break;
    }
    t->next_id = atomic_load_explicit(&t->sl->head, memory_order_relaxed);
    window_reset(t);
    return t;
}

void twig_close(twig_t *t)
{
    if (!t) return;
    if (t->sl && !t->orphaned) publish(t, TWIG_PULSE_WINDOW);
    if (t->tab) munmap((void *)t->tab, sizeof(twig_table_t));
    if (t->sl) munmap(t->sl, sizeof(twig_slot_t));
    if (t->coid != -1) name_close(t->coid);
    free(t);
}
