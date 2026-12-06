/*
 * twigd — QNX-Twig experiment and guardrail server.
 *
 * One thread, one channel. Everything that changes state arrives through
 * MsgReceive(): registrations and commands as synchronous messages
 * (MsgSend/MsgReply), telemetry and breaches as pulses from clients, and a
 * housekeeping pulse from a QNX timer. Because twigd is the only writer of
 * the flag table, there are no locks; because pulses carry the sender's
 * priority, a breach from a priority-50 control loop is handled at
 * priority 50 even though twigd itself runs at a normal priority.
 *
 * Two protection layers, both on the target, neither needing the host:
 *   1. deterministic: a client window with >= guard_misses deadline misses
 *      rolls back every non-default flag the client owns. While a
 *      non-default configuration is new (fewer than tail_min full windows
 *      since it was applied) the stricter warmup_guard applies instead.
 *      A sliding budget (>= miss_budget misses in the last 64 windows of a
 *      non-default configuration) catches sporadic misses that never reach
 *      the per-window count, e.g. heavy-tailed execution times.
 *      This layer cannot be disabled.
 *   2. predictive: an extreme-value fit of window maxima may roll back
 *      earlier, but only when its model checks pass (enough windows,
 *      independence, light tail); otherwise it only reports.
 *
 * Usage: twigd [-n name] [-o events.jsonl] [-g default_guard_misses] [-t tick_ms]
 * Parameters can be changed while running: twigctl config KEY VALUE.
 */
#include <twig/twig.h>

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <sys/iomsg.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>
#include <sys/trace.h>
#include <twig/trace.h>   /* after <sys/trace.h>: TWIG_HAVE_KTRACE */
#include <time.h>
#include <unistd.h>

#include "evt.h"
#include "sha256.h"

#ifdef QNXSIM
#define TWIG_PLATFORM    "linux-sim"     /* NOT QNX: see target/sim/qnxsim.h */
#else
#define TWIG_PLATFORM    "qnx"
#endif

#define MAX_BLOCKS       200
#define MAX_LATCH        4
#define TAIL_N           64           /* window maxima kept for the EVT fit */

typedef struct {
    int      active;
    int      scoid;
    pid_t    pid;
    char     app[TWIG_KEY_MAX];
    uint64_t period_ns, budget_ns;
    uint32_t window_cycles;
    uint32_t nflags;
    int32_t  index[TWIG_MAX_APP_FLAGS];
    twig_slot_t *sl;
    uint32_t last_id;
    /* rollback latency measurement */
    uint32_t rb_gen;
    uint64_t rb_first_miss_ns;
    uint64_t rb_detect_ns;
    /* predictive guardrail: window maxima since the last flag change */
    double   tail[TAIL_N];
    uint32_t tail_n, tail_head, tail_gen, tail_emit;
    uint32_t gen_misses;                 /* deadline misses since that change */
    uint32_t warm_n;                     /* full windows at the current gen   */
    uint32_t mring[TAIL_N];              /* misses of the last TAIL_N windows */
    uint32_t mhead, msum;
} client_t;

typedef struct {
    uint64_t cycles, misses, sum_ns, max_ns, washout_cycles;
    double   msum, msumsq;
    uint64_t mn;
    uint32_t hist[TWIG_HIST_BUCKETS];
} agg_t;

typedef struct {
    twig_exp_state_t state;
    twig_spec_t spec;
    int         flag;
    uint8_t     arm[MAX_BLOCKS];            /* 0 control, 1 treatment */
    uint32_t    gen[MAX_BLOCKS];
    uint64_t    end_ns[MAX_BLOCKS];
    agg_t       agg[MAX_BLOCKS];
    uint32_t    block;                      /* current block            */
    uint32_t    emitted;                    /* blocks already reported  */
    uint64_t    block_start_ns;
    uint32_t    trips;
    int         ended_reported;
    char        end_reason[96];
} exp_t;

static struct {
    const char    *name;
    name_attach_t *att;
    twig_table_t  *tab;
    client_t       cl[TWIG_MAX_CLIENTS];
    int64_t        latch[TWIG_MAX_FLAGS][MAX_LATCH];
    int            nlatch[TWIG_MAX_FLAGS];
    exp_t          exp;
    uint32_t       default_guard;
    uint32_t       tail_risk_ppm;        /* 0 disables the predictive guard */
    uint32_t       tail_min;             /* windows needed before predicting */
    uint32_t       tail_k_milli;         /* confidence multiplier k x 1000   */
    uint32_t       warmup_guard;         /* guard while a non-default config is new */
    uint32_t       miss_budget;          /* misses per TAIL_N windows of a non-default config */
    uint64_t       pulses_rejected;      /* pending count, logged once per tick */
    uint64_t       cmds_denied;          /* idem, for commands refused by credential */
    int            last_denied_pid;
    long           last_denied_uid;
    long           ctl_gid;              /* -G: this group may also change state (-1: none) */
    int            last_rejected_scoid;
    uint64_t       tick_ns;
    timer_t        timer;
    FILE          *ev;
    uint64_t       cps;
    volatile sig_atomic_t stop;
} S;

/* ------------------------------------------------------------- events ---- */

/* Tamper-evident ledger: every line ends with "h", the SHA-256 of the
 * previous line's h (64 hex chars) followed by this line's bytes up to,
 * not including, ',"h"'. A run starts with a "ledger" event whose
 * predecessor is 64 zeros. `python3 -m twig verify events.jsonl` replays it. */
static char ev_prev[65];
static uint64_t ev_seq;                  /* "seq": 0 for the ledger event */

/* JSON-safe copy of an arbitrary string for ev(): quotes, backslashes and
 * control characters are replaced, so no input can forge ledger fields.
 * Four rotating buffers allow several uses in one ev() call. */
static const char *esc(const char *in)
{
    static char buf[4][TWIG_REASON_MAX + 1];
    static int k;
    char *o = buf[k = (k + 1) & 3];
    size_t i = 0;
    for (; in && *in && i < TWIG_REASON_MAX; in++) {
        unsigned char ch = (unsigned char)*in;
        o[i++] = (ch < 0x20 || ch == '"' || ch == '\\' || ch >= 0x7f) ? '?' : (char)ch;
    }
    o[i] = 0;
    return o;
}

static void ev(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void ev(const char *fmt, ...)
{
    if (!S.ev) return;
    char line[4096];
    int n = snprintf(line, sizeof line, "{\"t\":%" PRIu64 ",\"seq\":%" PRIu64 ",", twig_now_ns(), ev_seq);
    va_list ap;
    va_start(ap, fmt);
    int m = vsnprintf(line + n, sizeof line - (size_t)n, fmt, ap);
    va_end(ap);
    if (m < 0 || (size_t)(n + m) >= sizeof line) n = snprintf(line, sizeof line,
        "{\"t\":%" PRIu64 ",\"seq\":%" PRIu64 ",\"ev\":\"truncated\"", twig_now_ns(), ev_seq);
    else n += m;
    twig_sha256_t c;
    twig_sha256_init(&c);
    twig_sha256_update(&c, ev_prev, 64);
    twig_sha256_update(&c, line, (size_t)n);
    twig_sha256_hex(&c, ev_prev);
    fprintf(S.ev, "%s,\"h\":\"%s\"}\n", line, ev_prev);
    fflush(S.ev);
    ev_seq++;
}

/* QNX kernel-trace markers (twig/trace.h) for the ledger line ev() has just
 * written: its seq and the first 16 hex digits of its h, so a trace event
 * names exactly one ledger line. Only on the rollback paths. TraceEvent()
 * does not block; with no tracelogger running nothing is recorded. */
#if TWIG_HAVE_KTRACE
static unsigned long long last_seq(void) { return ev_seq ? (unsigned long long)(ev_seq - 1) : 0ull; }
#endif

static void trace_rollback(const char *app, const char *key, int64_t from, int64_t to,
                           const char *mode, const twig_window_t *w)
{
#if TWIG_HAVE_KTRACE
    char s[TWIG_TRACE_STR_MAX];
    snprintf(s, sizeof s, TWIG_TRACE_FMT_ROLLBACK, app, key, (long long)from, (long long)to, mode,
             w->id, w->gen, last_seq(), ev_prev);
    (void)TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, TWIG_TRACE_ROLLBACK, s);
#else
    (void)app; (void)key; (void)from; (void)to; (void)mode; (void)w;
#endif
}

static void trace_applied(const char *app, uint32_t gen, uint64_t latency_us)
{
#if TWIG_HAVE_KTRACE
    char s[TWIG_TRACE_STR_MAX];
    snprintf(s, sizeof s, TWIG_TRACE_FMT_APPLIED, app, gen, (unsigned long long)latency_us, last_seq(), ev_prev);
    (void)TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, TWIG_TRACE_APPLIED, s);
#else
    (void)app; (void)gen; (void)latency_us;
#endif
}

/* Current (possibly inherited) priority of the handling thread: evidence
 * that QNX priority inheritance ran the guardrail at the client's level. */
static int handler_prio(void)
{
    struct sched_param p;
    int policy;
    if (pthread_getschedparam(pthread_self(), &policy, &p) != 0) return -1;
    return p.sched_curpriority;
}

/* --------------------------------------------------------- flag table ---- */

static void tab_begin(void)
{
    atomic_fetch_add_explicit(&S.tab->seq, 1u, memory_order_relaxed);
    atomic_thread_fence(memory_order_release);
}

static void tab_end(void)
{
    atomic_fetch_add_explicit(&S.tab->seq, 1u, memory_order_release);
}

static int find_flag(const char *key)
{
    for (uint32_t i = 0; i < S.tab->nflags; i++)
        if (strncmp(S.tab->flags[i].decl.key, key, TWIG_KEY_MAX) == 0) return (int)i;
    return -1;
}

static int latched(int f, int64_t v)
{
    for (int i = 0; i < S.nlatch[f]; i++) if (S.latch[f][i] == v) return 1;
    return 0;
}

static void latch(int f, int64_t v)
{
    if (latched(f, v)) return;
    if (S.nlatch[f] < MAX_LATCH) S.latch[f][S.nlatch[f]++] = v;
}

/* The value a flag returns to on rollback: the experiment control for the
 * flag under experiment, else the declared default. */
static int64_t safe_value(int f)
{
    if (S.exp.state == TWIG_EXP_RUNNING && f == S.exp.flag) return S.exp.spec.control;
    return S.tab->flags[f].decl.def;
}

static int config_safe(int slot)
{
    const client_t *c = &S.cl[slot];
    for (uint32_t i = 0; i < c->nflags; i++)
        if (S.tab->flags[c->index[i]].value != safe_value(c->index[i])) return 0;
    return 1;
}

/* Deterministic guard for one client: the stricter warm-up guard while a
 * non-default configuration has fewer than tail_min full windows behind it
 * (the predictive layer has no model yet), else the table guard. */
static uint32_t eff_guard(int slot)
{
    uint32_t g = S.tab->guard_misses;
    if (S.cl[slot].warm_n < S.tail_min && !config_safe(slot) && S.warmup_guard < g) g = S.warmup_guard;
    return g;
}

/* Call between tab_begin() and tab_end(). */
static void publish_guards(void)
{
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++)
        if (S.cl[i].active) S.tab->clients[i].guard_misses = eff_guard(i);
}

/* Apply n (flag, value) pairs as one generation. Clients pick the new
 * generation up at their next cycle boundary, never inside a cycle. */
static uint32_t apply(int n, const int *f, const int64_t *v)
{
    tab_begin();
    for (int i = 0; i < n; i++) S.tab->flags[f[i]].value = v[i];
    S.tab->gen++;
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++) S.cl[i].warm_n = 0;
    publish_guards();
    tab_end();
    return S.tab->gen;
}

static int valid_name(const char *s)
{
    size_t n = strnlen(s, TWIG_KEY_MAX);
    if (n == 0 || n >= TWIG_KEY_MAX) return 0;
    for (size_t i = 0; i < n; i++)
        if (!(islower((unsigned char)s[i]) || isdigit((unsigned char)s[i]) ||
              s[i] == '_' || s[i] == '.' || s[i] == '-')) return 0;
    return 1;
}

static void addr(char *buf, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void addr(char *buf, const char *fmt, ...)
{
    size_t n = strlen(buf);
    if (n + 4 >= TWIG_REASON_MAX) return;
    if (n) { strcpy(buf + n, "; "); n += 2; }
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf + n, TWIG_REASON_MAX - n, fmt, ap);
    va_end(ap);
}

/* ------------------------------------------------------- registration ---- */

static int decl_ok(const twig_decl_t *d, char *why)
{
    if (!valid_name(d->key)) { addr(why, "flag key invalid"); return 0; }
    if (d->type == TWIG_INT && d->min > d->max) {
        addr(why, "%s: min > max", d->key); return 0;
    }
    if (d->type == TWIG_ENUM) {
        if (d->nvariants < 2 || d->nvariants > TWIG_MAX_VARIANTS) {
            addr(why, "%s: enum needs 2..%d variants", d->key, TWIG_MAX_VARIANTS);
            return 0;
        }
        for (int i = 0; i < d->nvariants; i++)
            if (!valid_name(d->variants[i])) {
                addr(why, "%s: variant name invalid", d->key); return 0;
            }
    }
    if (d->type != TWIG_BOOL && d->type != TWIG_INT && d->type != TWIG_ENUM) {
        addr(why, "%s: unknown type", d->key); return 0;
    }
    if (!twig_value_valid(d, d->def)) { addr(why, "%s: default invalid", d->key); return 0; }
    return 1;
}

static void do_register(rcvid_t rcvid, const twig_msg_register_t *m,
                        const struct _msg_info *info)
{
    twig_reply_register_t r;
    memset(&r, 0, sizeof r);
    r.slot = -1;

    if (m->proto != TWIG_PROTO) addr(r.reason, "protocol %u unsupported", m->proto);
    if (!valid_name(m->app)) addr(r.reason, "app name invalid");
    if (m->nflags > TWIG_MAX_APP_FLAGS) addr(r.reason, "too many flags");
    if (m->period_ns == 0 || m->budget_ns == 0 || m->budget_ns > m->period_ns)
        addr(r.reason, "need 0 < budget <= period");
    if (m->window_cycles == 0 || m->window_cycles > 100000) addr(r.reason, "bad window");

    int slot = -1;
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++) if (!S.cl[i].active) { slot = i; break; }
    if (slot < 0) addr(r.reason, "no free client slot");

    int idx[TWIG_MAX_APP_FLAGS];
    uint32_t nnew = 0;
    for (uint32_t i = 0; !r.reason[0] && i < m->nflags; i++) {
        if (!decl_ok(&m->decl[i], r.reason)) break;
        for (uint32_t j = 0; j < i; j++)
            if (strncmp(m->decl[j].key, m->decl[i].key, TWIG_KEY_MAX) == 0)
                addr(r.reason, "%s: declared twice", m->decl[i].key);
        if (r.reason[0]) break;
        int f = find_flag(m->decl[i].key);
        if (f >= 0 && memcmp(&S.tab->flags[f].decl, &m->decl[i], sizeof(twig_decl_t)) != 0)
            addr(r.reason, "%s: declared differently by another app", m->decl[i].key);
        if (f < 0) {
            if (S.tab->nflags + nnew >= TWIG_MAX_FLAGS) addr(r.reason, "flag table full");
            else f = (int)(S.tab->nflags + nnew++);
        }
        idx[i] = f;
    }

    char shm[64];
    twig_slot_t *sl = NULL;
    if (!r.reason[0]) {
        snprintf(shm, sizeof shm, "/%s.s%d", S.name, slot);
        int fd = shm_open(shm, O_RDWR | O_CREAT | O_TRUNC, 0660);
        if (fd == -1 || ftruncate(fd, sizeof(twig_slot_t)) == -1 ||
            (sl = mmap(NULL, sizeof(twig_slot_t), PROT_READ | PROT_WRITE,
                       MAP_SHARED, fd, 0)) == MAP_FAILED) {
            sl = NULL;
            addr(r.reason, "slot shm: %s", strerror(errno));
        }
        if (fd != -1) close(fd);
    }
    if (r.reason[0]) {
        r.status = EINVAL;
        MsgReply(rcvid, EOK, &r, sizeof r);
        ev("\"ev\":\"register_rejected\",\"pid\":%d,\"reason\":\"%s\"", info->pid, esc(r.reason));
        return;
    }

    memset(sl, 0, sizeof *sl);
    sl->magic = TWIG_SLOT_MAGIC;

    client_t *c = &S.cl[slot];
    memset(c, 0, sizeof *c);
    c->active = 1;
    c->scoid = info->scoid;
    c->pid = info->pid;
    snprintf(c->app, sizeof c->app, "%s", m->app);
    c->period_ns = m->period_ns;
    c->budget_ns = m->budget_ns;
    c->window_cycles = m->window_cycles;
    c->nflags = m->nflags;
    c->sl = sl;

    tab_begin();
    for (uint32_t i = 0; i < m->nflags; i++) {
        twig_flag_t *fl = &S.tab->flags[idx[i]];
        if ((uint32_t)idx[i] >= S.tab->nflags) {
            fl->decl = m->decl[i];
            fl->value = m->decl[i].def;
            S.tab->nflags = (uint32_t)idx[i] + 1;
        }
        fl->owners |= 1u << slot;
        c->index[i] = r.index[i] = idx[i];
    }
    twig_client_info_t *ci = &S.tab->clients[slot];
    snprintf(ci->app, sizeof ci->app, "%s", m->app);
    ci->pid = info->pid;
    ci->active = 1;
    ci->period_ns = m->period_ns;
    ci->budget_ns = m->budget_ns;
    ci->window_cycles = m->window_cycles;
    ci->guard_misses = eff_guard(slot);
    tab_end();

    r.slot = slot;
    MsgReply(rcvid, EOK, &r, sizeof r);
    ev("\"ev\":\"client\",\"state\":\"up\",\"app\":\"%s\",\"pid\":%d,\"slot\":%d,"
       "\"prio\":%d,\"period_ns\":%" PRIu64 ",\"budget_ns\":%" PRIu64 ","
       "\"window_cycles\":%u",
       c->app, c->pid, slot, info->priority, c->period_ns, c->budget_ns, c->window_cycles);
}

static void exp_finish(twig_exp_state_t st, const char *reason, uint64_t now);

static void client_down(int slot)
{
    client_t *c = &S.cl[slot];
    char shm[64];
    tab_begin();
    for (uint32_t i = 0; i < c->nflags; i++) S.tab->flags[c->index[i]].owners &= ~(1u << slot);
    S.tab->clients[slot].active = 0;
    tab_end();
    munmap(c->sl, sizeof(twig_slot_t));
    snprintf(shm, sizeof shm, "/%s.s%d", S.name, slot);
    shm_unlink(shm);
    ev("\"ev\":\"client\",\"state\":\"down\",\"app\":\"%s\",\"pid\":%d,\"slot\":%d",
       c->app, c->pid, slot);
    c->active = 0;
    /* No application left to measure: the experiment cannot produce valid
     * blocks any more. Restore control and end it. */
    if (S.exp.state == TWIG_EXP_RUNNING && S.tab->flags[S.exp.flag].owners == 0) {
        int f = S.exp.flag;
        int64_t v = S.exp.spec.control;
        exp_finish(TWIG_EXP_ABORTED, "application exited during the experiment", twig_now_ns());
        apply(1, &f, &v);
    }
}

/* --------------------------------------------------------- experiment ---- */

/* How long to wait after a block ends before reporting it: long enough for
 * the variant-pure window closed at the switch to arrive. Derived from the
 * live tick and the slowest registered loop rather than fixed. */
static uint64_t grace_ns(void)
{
    uint64_t g = 3 * S.tick_ns;
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++)
        if (S.cl[i].active && 4 * S.cl[i].period_ns > g) g = 4 * S.cl[i].period_ns;
    return g + 20000000ull;
}

static uint64_t splitmix64(uint64_t *s)
{
    uint64_t z = (*s += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}

/* The deterministic safety authority. Every reason is reported; nothing an
 * operator or an AI planner sends can bypass these checks. */
static int admit(const twig_spec_t *sp, char *why)
{
    if (!valid_name(sp->id)) addr(why, "experiment id invalid");
    if (S.exp.state == TWIG_EXP_RUNNING) addr(why, "experiment %s already running", S.exp.spec.id);
    else if (S.exp.state != TWIG_EXP_IDLE && !S.exp.ended_reported)
        addr(why, "experiment %s still reporting results", S.exp.spec.id);
    int f = find_flag(sp->key);
    if (f < 0) { addr(why, "unknown flag '%s'", esc(sp->key)); return 0; }
    const twig_flag_t *fl = &S.tab->flags[f];
    if (!fl->owners) addr(why, "no live application declares '%s'", sp->key);
    if (sp->control == sp->treatment) addr(why, "control equals treatment");
    if (!twig_value_valid(&fl->decl, sp->control)) addr(why, "control outside declared schema");
    if (!twig_value_valid(&fl->decl, sp->treatment)) addr(why, "treatment outside declared schema");
    if (latched(f, sp->treatment)) addr(why, "treatment previously tripped the guardrail (twigctl clear %s)", sp->key);
    if (sp->blocks < 2 || sp->blocks > MAX_BLOCKS || (sp->blocks & 1u))
        addr(why, "blocks must be even, 2..%d", MAX_BLOCKS);
    if (sp->block_ms < 50 || sp->block_ms > 60000) addr(why, "block_ms must be 50..60000");
    if (sp->guard_misses == 0) addr(why, "guardrail cannot be disabled (guard_misses >= 1)");
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++) {
        const client_t *c = &S.cl[i];
        if (!c->active || !(fl->owners & (1u << i))) continue;
        uint64_t block_ns = (uint64_t)sp->block_ms * 1000000ull;
        uint64_t win_ns = (uint64_t)c->window_cycles * c->period_ns;
        uint64_t block_cycles = block_ns / c->period_ns;
        if (block_ns < 2 * win_ns)
            addr(why, "%s: block shorter than 2 telemetry windows (%" PRIu64 " ms)",
                 c->app, (uint64_t)(2 * win_ns / 1000000ull));
        if ((uint64_t)sp->washout_cycles * 2 > block_cycles)
            addr(why, "%s: washout exceeds half a block (%" PRIu64 " cycles)",
                 c->app, block_cycles / 2);
        if (sp->guard_misses > c->window_cycles)
            addr(why, "%s: guard_misses above window size %u", c->app, c->window_cycles);
    }
    return why[0] == 0;
}

static void set_guard(uint32_t g)
{
    tab_begin();
    S.tab->guard_misses = g;
    publish_guards();
    tab_end();
}

static void exp_enter_block(uint64_t now)
{
    exp_t *e = &S.exp;
    int f = e->flag;
    int64_t v = e->arm[e->block] ? e->spec.treatment : e->spec.control;
    e->gen[e->block] = apply(1, &f, &v);
    e->block_start_ns = now;
    ev("\"ev\":\"block_start\",\"id\":\"%s\",\"block\":%u,\"arm\":\"%c\",\"value\":%" PRId64 ",\"gen\":%u",
       e->spec.id, e->block, e->arm[e->block] ? 'T' : 'C', v, e->gen[e->block]);
}

static void exp_start(const twig_spec_t *sp)
{
    exp_t *e = &S.exp;
    memset(e, 0, sizeof *e);
    e->spec = *sp;
    e->flag = find_flag(sp->key);
    uint64_t rng = sp->seed;
    char sched[MAX_BLOCKS + 1];
    for (uint32_t p = 0; p < sp->blocks / 2; p++) {   /* paired switchback */
        uint8_t first = (uint8_t)(splitmix64(&rng) & 1u);
        e->arm[2 * p] = first;
        e->arm[2 * p + 1] = (uint8_t)!first;
    }
    for (uint32_t b = 0; b < sp->blocks; b++) sched[b] = e->arm[b] ? 'T' : 'C';
    sched[sp->blocks] = 0;
    e->state = TWIG_EXP_RUNNING;
    set_guard(sp->guard_misses);
    /* Human-readable values for reports: enum variant names, else numbers. */
    const twig_decl_t *d = &S.tab->flags[e->flag].decl;
    char cname[TWIG_VNAME_MAX + 24], tname[TWIG_VNAME_MAX + 24];
    if (d->type == TWIG_ENUM) {
        snprintf(cname, sizeof cname, "%s", d->variants[sp->control]);
        snprintf(tname, sizeof tname, "%s", d->variants[sp->treatment]);
    } else if (d->type == TWIG_BOOL) {
        snprintf(cname, sizeof cname, "%s", sp->control ? "true" : "false");
        snprintf(tname, sizeof tname, "%s", sp->treatment ? "true" : "false");
    } else {
        snprintf(cname, sizeof cname, "%" PRId64, sp->control);
        snprintf(tname, sizeof tname, "%" PRId64, sp->treatment);
    }
    ev("\"ev\":\"exp_start\",\"id\":\"%s\",\"key\":\"%s\",\"control\":%" PRId64 ",\"treatment\":%" PRId64 ","
       "\"control_name\":\"%s\",\"treatment_name\":\"%s\","
       "\"blocks\":%u,\"block_ms\":%u,\"washout_cycles\":%u,\"guard_misses\":%u,"
       "\"seed\":%" PRIu64 ",\"schedule\":\"%s\"",
       sp->id, sp->key, sp->control, sp->treatment, cname, tname, sp->blocks, sp->block_ms,
       sp->washout_cycles, sp->guard_misses, sp->seed, sched);
    exp_enter_block(twig_now_ns());
}

static void emit_block(uint32_t b, int partial)
{
    exp_t *e = &S.exp;
    agg_t *a = &e->agg[b];
    double mmean = a->mn ? a->msum / (double)a->mn : 0.0;
    double mvar = a->mn > 1 ? (a->msumsq - a->msum * a->msum / (double)a->mn) / (double)(a->mn - 1) : 0.0;
    if (mvar < 0) mvar = 0;
    ev("\"ev\":\"block\",\"id\":\"%s\",\"block\":%u,\"arm\":\"%c\",\"cycles\":%" PRIu64 ","
       "\"misses\":%" PRIu64 ",\"mean_ns\":%" PRIu64 ",\"p50_ns\":%" PRIu64 ",\"p99_ns\":%" PRIu64 ","
       "\"max_ns\":%" PRIu64 ",\"metric_mean\":%.9g,\"metric_var\":%.9g,\"metric_n\":%" PRIu64 ","
       "\"washout_cycles\":%" PRIu64 ",\"partial\":%d",
       e->spec.id, b, e->arm[b] ? 'T' : 'C', a->cycles, a->misses,
       a->cycles ? a->sum_ns / a->cycles : 0,
       twig_hist_quantile_ns(a->hist, a->cycles, 0.50),
       twig_hist_quantile_ns(a->hist, a->cycles, 0.99),
       a->max_ns, mmean, mvar, a->mn, a->washout_cycles, partial);
}

static void exp_finish(twig_exp_state_t st, const char *reason, uint64_t now)
{
    exp_t *e = &S.exp;
    e->state = st;
    snprintf(e->end_reason, sizeof e->end_reason, "%s", reason);
    if (e->block < e->spec.blocks) e->end_ns[e->block] = now;  /* partial block */
    set_guard(S.default_guard);
}

static void exp_tick(uint64_t now)
{
    exp_t *e = &S.exp;
    if (e->state == TWIG_EXP_RUNNING &&
        now - e->block_start_ns >= (uint64_t)e->spec.block_ms * 1000000ull) {
        e->end_ns[e->block] = now;
        if (++e->block == e->spec.blocks) {
            int f = e->flag;
            int64_t v = e->spec.control;
            apply(1, &f, &v);
            exp_finish(TWIG_EXP_DONE, "completed", now);
        } else {
            exp_enter_block(now);
        }
    }
    if (e->state == TWIG_EXP_IDLE) return;
    /* Report a block only after a grace period, so the variant-pure window
     * that closed at the switch has arrived. */
    while (e->emitted < e->spec.blocks && e->end_ns[e->emitted] &&
           now >= e->end_ns[e->emitted] + grace_ns()) {
        emit_block(e->emitted, e->state == TWIG_EXP_ABORTED && e->emitted == e->block);
        e->emitted++;
    }
    if (e->state != TWIG_EXP_RUNNING && !e->ended_reported &&
        (e->emitted >= e->spec.blocks || e->end_ns[e->emitted] == 0)) {
        e->ended_reported = 1;
        ev("\"ev\":\"exp_end\",\"id\":\"%s\",\"state\":\"%s\",\"reason\":\"%s\",\"trips\":%u",
           e->spec.id, e->state == TWIG_EXP_DONE ? "done" : "aborted", e->end_reason, e->trips);
    }
}

/* ---------------------------------------------------------- guardrail ---- */

/* Roll back every flag this client owns that is not at its safe value
 * (the experiment control for the experiment flag, else the declared
 * default). Returns the number of flags rolled back. */
static int guard_rollback(int slot, const twig_window_t *w, uint64_t now, const char *mode)
{
    client_t *c = &S.cl[slot];
    exp_t *e = &S.exp;
    int f[TWIG_MAX_APP_FLAGS];
    int64_t v[TWIG_MAX_APP_FLAGS];
    int n = 0, hit_exp = 0;
    for (uint32_t i = 0; i < c->nflags; i++) {
        int fi = c->index[i];
        const twig_flag_t *fl = &S.tab->flags[fi];
        int64_t safe = safe_value(fi);
        if (fl->value == safe) continue;
        latch(fi, fl->value);
        ev("\"ev\":\"rollback\",\"app\":\"%s\",\"key\":\"%s\",\"from\":%" PRId64 ",\"to\":%" PRId64 ","
           "\"window_misses\":%u,\"window_cycles\":%u,\"misses_since_change\":%u,"
           "\"mode\":\"%s\",\"handler_prio\":%d",
           c->app, fl->decl.key, fl->value, safe, w->misses, w->cycles, c->gen_misses, mode,
           handler_prio());
        trace_rollback(c->app, fl->decl.key, fl->value, safe, mode, w);
        if (fi == e->flag) hit_exp = 1;
        f[n] = fi;
        v[n++] = safe;
    }
    if (!n) return 0;
    uint32_t g = apply(n, f, v);
    c->rb_gen = g;
    c->rb_first_miss_ns = w->first_miss_ns;
    c->rb_detect_ns = now;
    if (hit_exp && e->state == TWIG_EXP_RUNNING) {
        e->trips++;
        exp_finish(TWIG_EXP_ABORTED, strcmp(mode, "predictive") == 0
                   ? "guardrail: treatment tail predicted to breach the deadline budget"
                   : strcmp(mode, "warmup") == 0
                   ? "guardrail: deadline miss while the treatment was in warm-up"
                   : strcmp(mode, "budget") == 0
                   ? "guardrail: treatment exhausted its deadline-miss budget"
                   : "guardrail: treatment breached deadline budget", now);
    }
    return n;
}

/* Did this client window run the experiment treatment? */
static int ran_treatment(int slot, uint32_t gen)
{
    exp_t *e = &S.exp;
    if (e->state != TWIG_EXP_RUNNING || !(S.tab->flags[e->flag].owners & (1u << slot))) return 0;
    for (uint32_t b = 0; b <= e->block && b < e->spec.blocks; b++)
        if (e->gen[b] == gen) return e->arm[b];
    return 0;
}

static void on_breach(int slot, const twig_window_t *w, uint64_t now, const char *mode)
{
    client_t *c = &S.cl[slot];
    exp_t *e = &S.exp;
    if (c->rb_gen && w->gen < c->rb_gen) return;          /* already rolled back */
    if (w->gen == S.tab->gen && guard_rollback(slot, w, now, mode)) return;
    if (ran_treatment(slot, w->gen)) {
        if (S.tab->flags[e->flag].value == e->spec.treatment) { guard_rollback(slot, w, now, mode); return; }
        /* The treatment block already ended: still a trip. */
        latch(e->flag, e->spec.treatment);
        ev("\"ev\":\"rollback\",\"app\":\"%s\",\"key\":\"%s\",\"from\":%" PRId64 ",\"to\":%" PRId64 ","
           "\"window_misses\":%u,\"window_cycles\":%u,\"late\":1",
           c->app, e->spec.key, e->spec.treatment, e->spec.control, w->misses, w->cycles);
        trace_rollback(c->app, e->spec.key, e->spec.treatment, e->spec.control, "late", w);
        e->trips++;
        exp_finish(TWIG_EXP_ABORTED, "guardrail: treatment breached deadline budget", now);
        return;
    }
    ev("\"ev\":\"baseline_breach\",\"app\":\"%s\",\"gen\":%u,\"misses\":%u,\"cycles\":%u",
       c->app, w->gen, w->misses, w->cycles);
}

/* ---------------------------------------------------------- telemetry ---- */

static int read_window(twig_slot_t *sl, uint32_t id, twig_window_t *out)
{
    twig_window_t *src = &sl->ring[id % TWIG_RING];
    for (int i = 0; i < 4; i++) {
        uint32_t s1 = atomic_load_explicit(&src->seq, memory_order_acquire);
        if (s1 & 1u) continue;
        memcpy(out, src, sizeof *out);
        atomic_thread_fence(memory_order_acquire);
        if (atomic_load_explicit(&src->seq, memory_order_relaxed) == s1 && out->id == id) return 0;
    }
    return -1;
}

/* Predictive layer. Fits a Gumbel tail to the window maxima observed since
 * the last flag change and rolls back a non-safe configuration when the
 * fitted probability that a window's worst cycle exceeds the budget is
 * confidently above tail_risk_ppm (lower k-sigma bound, tail_k_milli).
 * It acts only when the model checks pass (evt.h: independence, light tail,
 * non-degenerate) and at least tail_min full windows exist; otherwise it
 * reports its status and the deterministic layer alone protects the loop.
 * It is an estimate, not a guarantee: its measured behaviour (simulation
 * only so far) is in docs/STATISTICAL_VALIDATION.md. Returns 1 if it rolled back. */
static int tail_update(int slot, const twig_window_t *w, uint64_t now)
{
    client_t *c = &S.cl[slot];
    if (w->gen != c->tail_gen) {
        c->tail_gen = w->gen;
        c->tail_n = c->tail_head = c->tail_emit = 0;
        c->gen_misses = 0;
        memset(c->mring, 0, sizeof c->mring);
        c->mhead = c->msum = 0;
    }
    c->gen_misses += w->misses;
    c->msum += w->misses - c->mring[c->mhead];          /* sliding miss budget */
    c->mring[c->mhead] = w->misses;
    c->mhead = (c->mhead + 1) % TAIL_N;
    /* Windows cut short by a flag change or breach are not block maxima of
     * the same size: keep them out of the fit. */
    if (w->cycles < c->window_cycles) return 0;
    if (w->gen == S.tab->gen && c->warm_n < UINT32_MAX && ++c->warm_n == S.tail_min) {
        tab_begin();                      /* warm-up over: normal guard again */
        publish_guards();
        tab_end();
    }
    c->tail[c->tail_head] = (double)w->max_ns;
    c->tail_head = (c->tail_head + 1) % TAIL_N;
    if (c->tail_n < TAIL_N) c->tail_n++;
    if (c->tail_n < S.tail_min || c->tail_n < 4) return 0;

    double x[TAIL_N];
    for (uint32_t i = 0; i < c->tail_n; i++)
        x[i] = c->tail[(c->tail_head + TAIL_N - c->tail_n + i) % TAIL_N];
    twig_evt_t g;
    if (twig_evt_fit(x, c->tail_n, (double)c->budget_ns, S.tail_k_milli / 1000.0, &g) != 0) return 0;

    double risk = S.tail_risk_ppm / 1e6;
    double wph = 3600e9 / ((double)c->window_cycles * (double)c->period_ns);
    int act = S.tail_risk_ppm && g.status == TWIG_EVT_OK && g.p_exceed_lo > risk && w->gen == S.tab->gen &&
              !config_safe(slot);
    if (act || ++c->tail_emit % 8 == 1) {
        ev("\"ev\":\"tail\",\"app\":\"%s\",\"gen\":%u,\"n\":%u,\"mu_ns\":%.0f,\"beta_ns\":%.1f,"
           "\"budget_ns\":%" PRIu64 ",\"p_exceed_window\":%.3e,\"p_exceed_lo\":%.3e,\"breaches_per_hour\":%.3g,"
           "\"pwcet_1e6_ns\":%.0f,\"pwcet_1e9_ns\":%.0f,\"runs_z\":%.2f,\"r1\":%.3f,\"xi\":%.3f,"
           "\"independent\":%d,\"degenerate\":%d,\"model\":\"%s\",\"acts\":%d,\"misses_since_change\":%u",
           c->app, w->gen, g.n, g.mu, g.beta, c->budget_ns, g.p_exceed, g.p_exceed_lo, g.p_exceed * wph,
           g.pwcet_1e6, g.pwcet_1e9, g.runs_z, g.r1, g.xi, g.independent, g.degenerate,
           twig_evt_status_name(g.status), act, c->gen_misses);
    }
    return act && guard_rollback(slot, w, now, "predictive");
}

static void on_window(int slot, const twig_window_t *w, uint64_t now)
{
    client_t *c = &S.cl[slot];
    exp_t *e = &S.exp;

    if (w->cycles == 0 || w->cycles > 10000000u || w->misses > w->cycles) {
        ev("\"ev\":\"window_invalid\",\"app\":\"%s\",\"id\":%u", c->app, w->id);
        return;
    }
    ev("\"ev\":\"window\",\"app\":\"%s\",\"id\":%u,\"gen\":%u,\"cycles\":%u,\"misses\":%u,"
       "\"mean_ns\":%" PRIu64 ",\"p99_ns\":%" PRIu64 ",\"max_ns\":%" PRIu64 ","
       "\"metric_mean\":%.9g,\"breach\":%u,\"t_start\":%" PRIu64,
       c->app, w->id, w->gen, w->cycles, w->misses, w->sum_ns / w->cycles,
       twig_hist_quantile_ns(w->hist, w->cycles, 0.99), w->max_ns,
       w->metric_n ? w->metric_sum / w->metric_n : 0.0, w->breach, w->t_start_ns);

    /* First window running the rolled-back generation: rollback complete. */
    if (c->rb_gen && w->gen == c->rb_gen) {
        ev("\"ev\":\"rollback_applied\",\"app\":\"%s\",\"gen\":%u,\"detect_us\":%.1f,\"latency_us\":%.1f,"
           "\"before_first_miss\":%d",
           c->app, w->gen,
           c->rb_first_miss_ns ? (double)(c->rb_detect_ns - c->rb_first_miss_ns) / 1000.0 : 0.0,
           (double)(w->t_start_ns - (c->rb_first_miss_ns ? c->rb_first_miss_ns : c->rb_detect_ns)) / 1000.0,
           c->rb_first_miss_ns == 0);
        uint64_t base = c->rb_first_miss_ns ? c->rb_first_miss_ns : c->rb_detect_ns;
        trace_applied(c->app, w->gen, w->t_start_ns > base ? (w->t_start_ns - base) / 1000u : 0u);
        c->rb_gen = 0;
    }

    /* Attribute to an experiment block (statistics exclude washout; the
     * guardrail below never does). */
    if (e->state != TWIG_EXP_IDLE && (S.tab->flags[e->flag].owners & (1u << slot))) {
        uint32_t top = e->block < e->spec.blocks ? e->block : e->spec.blocks - 1;
        for (int64_t b = top; b >= 0; b--) {
            if (e->gen[b] != w->gen) continue;
            agg_t *a = &e->agg[b];
            if (w->since_change < e->spec.washout_cycles) { a->washout_cycles += w->cycles; break; }
            a->cycles += w->cycles;
            a->misses += w->misses;
            a->sum_ns += w->sum_ns;
            if (w->max_ns > a->max_ns) a->max_ns = w->max_ns;
            for (int k = 0; k < TWIG_HIST_BUCKETS; k++) a->hist[k] += w->hist[k];
            a->msum += w->metric_sum;
            a->msumsq += w->metric_sumsq;
            a->mn += w->metric_n;
            break;
        }
    }

    if (tail_update(slot, w, now)) return;

    uint32_t gm = S.tab->clients[slot].guard_misses;
    if (w->breach || (gm && w->misses >= gm))
        on_breach(slot, w, now, gm < S.tab->guard_misses ? "warmup" : "reactive");
    else if (w->gen == c->tail_gen && c->msum >= S.miss_budget && !config_safe(slot))
        on_breach(slot, w, now, "budget");
}

static void drain(int slot, uint64_t now)
{
    client_t *c = &S.cl[slot];
    uint32_t head = atomic_load_explicit(&c->sl->head, memory_order_acquire);
    if (head - c->last_id > TWIG_RING) {
        ev("\"ev\":\"drop\",\"app\":\"%s\",\"lost\":%u", c->app, head - c->last_id - TWIG_RING);
        c->last_id = head - TWIG_RING;
    }
    for (; c->last_id != head; c->last_id++) {
        twig_window_t w;
        if (read_window(c->sl, c->last_id, &w) == 0) on_window(slot, &w, now);
        else ev("\"ev\":\"torn\",\"app\":\"%s\",\"id\":%u", c->app, c->last_id);
    }
}

/* ------------------------------------------------------------- timer ---- */

static int set_tick(uint64_t ns)
{
    struct itimerspec its = {
        .it_value    = { (time_t)(ns / 1000000000ull), (long)(ns % 1000000000ull) },
        .it_interval = { (time_t)(ns / 1000000000ull), (long)(ns % 1000000000ull) },
    };
    if (timer_settime(S.timer, 0, &its, NULL) == -1) return -1;
    S.tick_ns = ns;
    tab_begin();
    S.tab->tick_us = (uint32_t)(ns / 1000ull);
    tab_end();
    return 0;
}

static int start_tick_timer(int chid, uint64_t ns)
{
    int coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) return -1;
    struct sigevent sev;
    SIGEV_PULSE_INIT(&sev, coid, SIGEV_PULSE_PRIO_INHERIT, TWIG_PULSE_TICK, 0);
    if (timer_create(CLOCK_MONOTONIC, &sev, &S.timer) == -1) return -1;
    return set_tick(ns);
}

/* ----------------------------------------------------------- commands ---- */

static void fill_status(twig_reply_cmd_t *r)
{
    r->gen = S.tab->gen;
    r->exp_state = S.exp.state;
    r->exp_block = S.exp.block;
    r->exp_blocks = S.exp.spec.blocks;
    r->trips = S.exp.trips;
    snprintf(r->exp_id, sizeof r->exp_id, "%s", S.exp.spec.id);
    r->ledger_seq = ev_seq ? ev_seq - 1 : 0;   /* seq of the event whose h is ledger_head */
    memcpy(r->ledger_head, ev_prev, 65);
}

/* Commands that change state (SET, START, ABORT, CLEAR, CONFIG) are accepted
 * only from root, from twigd's own effective uid, or from a process whose
 * effective gid is the group given with -G. STATUS and VALIDATE are read-only and
 * open to any local process. The credentials come from the kernel for the
 * sender's connection (ConnectClientInfo on the scoid), not from the message. */
static int mutating(uint16_t type)
{
    return type == TWIG_MSG_SET || type == TWIG_MSG_START || type == TWIG_MSG_ABORT ||
           type == TWIG_MSG_CLEAR || type == TWIG_MSG_CONFIG;
}

static int authorized(const struct _msg_info *info, long *uid_out)
{
    struct _client_info ci;
    *uid_out = -1;
    if (ConnectClientInfo(info->scoid, &ci, 0) == -1) return 0;     /* sender gone: deny */
    *uid_out = (long)ci.cred.euid;
    if (ci.cred.euid == 0 || ci.cred.euid == geteuid()) return 1;
    /* Effective gid only. Supplementary groups are deliberately not read: the
     * call asked for 0 of them, and cred.ngroups may count groups the kernel
     * did not copy, so reading grouplist would read uninitialised memory. */
    if (S.ctl_gid >= 0 && (long)ci.cred.egid == S.ctl_gid) return 1;
    return 0;
}

static void do_command(rcvid_t rcvid, const twig_msg_cmd_t *m, const struct _msg_info *info)
{
    twig_reply_cmd_t r;
    memset(&r, 0, sizeof r);
    char key[TWIG_KEY_MAX + 1];
    snprintf(key, sizeof key, "%.*s", TWIG_KEY_MAX, m->key);

    long uid;
    if (mutating(m->hdr.type) && !authorized(info, &uid)) {
        /* counted and logged once per tick, like rejected pulses */
        S.cmds_denied++;
        S.last_denied_pid = info->pid;
        S.last_denied_uid = uid;
        r.status = EPERM;
        addr(r.reason, "not permitted: state-changing commands need root, twigd's uid or the -G group");
        fill_status(&r);
        MsgReply(rcvid, EOK, &r, sizeof r);
        return;
    }

    switch (m->hdr.type) {
    case TWIG_MSG_SET: {
        int f = find_flag(key);
        if (f < 0) { addr(r.reason, "unknown flag"); r.status = ENOENT; break; }
        if (!twig_value_valid(&S.tab->flags[f].decl, m->value)) {
            addr(r.reason, "value outside declared schema"); r.status = EINVAL; break;
        }
        if (latched(f, m->value)) {
            addr(r.reason, "value tripped the guardrail earlier; clear it first"); r.status = EPERM; break;
        }
        if (S.exp.state == TWIG_EXP_RUNNING && f == S.exp.flag) {
            addr(r.reason, "flag under experiment %s", S.exp.spec.id); r.status = EBUSY; break;
        }
        int64_t v = m->value;
        apply(1, &f, &v);
        ev("\"ev\":\"set\",\"key\":\"%s\",\"value\":%" PRId64 ",\"gen\":%u,\"by_pid\":%d",
           key, v, S.tab->gen, info->pid);
        break;
    }
    case TWIG_MSG_VALIDATE:
    case TWIG_MSG_START: {
        twig_spec_t sp = m->spec;
        sp.id[TWIG_KEY_MAX - 1] = sp.key[TWIG_KEY_MAX - 1] = 0;
        if (!admit(&sp, r.reason)) {
            r.status = EINVAL;
            ev("\"ev\":\"admission\",\"id\":\"%s\",\"ok\":0,\"reasons\":\"%s\"",
               valid_name(sp.id) ? sp.id : "?", esc(r.reason));
            break;
        }
        ev("\"ev\":\"admission\",\"id\":\"%s\",\"ok\":1", sp.id);
        if (m->hdr.type == TWIG_MSG_START) exp_start(&sp);
        break;
    }
    case TWIG_MSG_ABORT:
        if (S.exp.state != TWIG_EXP_RUNNING) { addr(r.reason, "no experiment running"); r.status = ESRCH; break; }
        /* A retried or delayed abort must not stop a different, newer
         * experiment: when the caller names one, it has to be the current one. */
        if (m->spec.id[0] && strncmp(m->spec.id, S.exp.spec.id, TWIG_KEY_MAX) != 0) {
            addr(r.reason, "experiment '%s' is not the running one", esc(m->spec.id));
            r.status = ESRCH;
            break;
        }
        {
            int f = S.exp.flag;
            int64_t v = S.exp.spec.control;
            apply(1, &f, &v);
            exp_finish(TWIG_EXP_ABORTED, "aborted by operator", twig_now_ns());
            ev("\"ev\":\"abort\",\"id\":\"%s\",\"by_pid\":%d", S.exp.spec.id, info->pid);
        }
        break;
    case TWIG_MSG_CLEAR: {
        int f = find_flag(key);
        if (f < 0) { addr(r.reason, "unknown flag"); r.status = ENOENT; break; }
        S.nlatch[f] = 0;
        ev("\"ev\":\"clear\",\"key\":\"%s\",\"by_pid\":%d", key, info->pid);
        break;
    }
    case TWIG_MSG_CONFIG:
        if (!strcmp(key, "guard_misses")) {
            if (m->value < 1 || m->value > 100000) { addr(r.reason, "guard_misses must be 1..100000"); r.status = EINVAL; break; }
            S.default_guard = (uint32_t)m->value;
            if (S.exp.state != TWIG_EXP_RUNNING) set_guard(S.default_guard);
        } else if (!strcmp(key, "tick_ms")) {
            if (m->value < 1 || m->value > 1000) { addr(r.reason, "tick_ms must be 1..1000"); r.status = EINVAL; break; }
            if (set_tick((uint64_t)m->value * 1000000ull) == -1) { addr(r.reason, "timer_settime failed"); r.status = errno; break; }
        } else if (!strcmp(key, "tail_risk_ppm")) {
            if (m->value < 0 || m->value > 1000000) { addr(r.reason, "tail_risk_ppm must be 0..1000000 (0 = off)"); r.status = EINVAL; break; }
            S.tail_risk_ppm = (uint32_t)m->value;
        } else if (!strcmp(key, "tail_min_windows")) {
            if (m->value < 4 || m->value > TAIL_N) { addr(r.reason, "tail_min_windows must be 4..%d", TAIL_N); r.status = EINVAL; break; }
            S.tail_min = (uint32_t)m->value;
            tab_begin(); publish_guards(); tab_end();
        } else if (!strcmp(key, "tail_k_milli")) {
            if (m->value < 0 || m->value > 5000) { addr(r.reason, "tail_k_milli must be 0..5000"); r.status = EINVAL; break; }
            S.tail_k_milli = (uint32_t)m->value;
        } else if (!strcmp(key, "miss_budget")) {
            if (m->value < 1 || m->value > 100000) { addr(r.reason, "miss_budget must be 1..100000"); r.status = EINVAL; break; }
            S.miss_budget = (uint32_t)m->value;
        } else if (!strcmp(key, "warmup_guard")) {
            if (m->value < 1 || m->value > 100000) { addr(r.reason, "warmup_guard must be 1..100000"); r.status = EINVAL; break; }
            S.warmup_guard = (uint32_t)m->value;
            tab_begin(); publish_guards(); tab_end();
        } else { addr(r.reason, "unknown parameter (guard_misses|tick_ms|tail_risk_ppm|tail_min_windows|tail_k_milli|warmup_guard|miss_budget)"); r.status = ENOENT; break; }
        ev("\"ev\":\"config\",\"key\":\"%s\",\"value\":%" PRId64 ",\"by_pid\":%d", key, m->value, info->pid);
        break;
    case TWIG_MSG_STATUS:
        break;
    }
    fill_status(&r);
    MsgReply(rcvid, EOK, &r, sizeof r);
}

/* --------------------------------------------------------------- main ---- */

static void on_signal(int sig) { (void)sig; S.stop = 1; }

typedef union {
    struct _pulse        pulse;
    twig_hdr_t           hdr;
    twig_msg_register_t  reg;
    twig_msg_cmd_t       cmd;
} twig_rxmsg_t;

int main(int argc, char **argv)
{
    const char *evpath = "/tmp/twig-events.jsonl";
    S.name = getenv("TWIG_NAME");
    if (!S.name || !*S.name) S.name = TWIG_DEFAULT_NAME;
    S.default_guard = 5;
    S.tail_risk_ppm = 1000;              /* 0.1 % per window */
    S.tail_min = 12;
    S.tail_k_milli = 1000;
    S.warmup_guard = 1;                  /* any miss while a new config warms up */
    S.miss_budget = 3;                   /* misses per 64 windows of a non-default config */
    uint64_t tick_ms = 10;
    int opt;
    S.ctl_gid = -1;
    while ((opt = getopt(argc, argv, "n:o:g:t:G:")) != -1) {
        switch (opt) {
        case 'n': S.name = optarg; break;
        case 'o': evpath = optarg; break;
        case 'g': S.default_guard = (uint32_t)strtoul(optarg, NULL, 10); break;
        case 't': tick_ms = strtoull(optarg, NULL, 10); break;
        case 'G': S.ctl_gid = strtol(optarg, NULL, 10); break;
        default:
            fprintf(stderr, "usage: twigd [-n name] [-o events.jsonl|-] [-g guard_misses] [-t tick_ms] "
                            "[-G control_gid]\n");
            return 2;
        }
    }
    if (!valid_name(S.name)) { fprintf(stderr, "twigd: invalid name\n"); return 2; }
    if (S.default_guard < 1 || tick_ms < 1 || tick_ms > 1000) {
        fprintf(stderr, "twigd: need -g >= 1 and -t 1..1000\n"); return 2;
    }
    S.ev = strcmp(evpath, "-") == 0 ? stdout : fopen(evpath, "a");
    if (!S.ev) { perror("twigd: events"); return 1; }
    memset(ev_prev, '0', 64);
    ev("\"ev\":\"ledger\",\"alg\":\"sha256-chain\",\"pid\":%d,\"platform\":\"%s\"", (int)getpid(), TWIG_PLATFORM);

    char shm[64];
    snprintf(shm, sizeof shm, "/%s", S.name);
    int fd = shm_open(shm, O_RDWR | O_CREAT | O_TRUNC, 0644);
    if (fd == -1 || ftruncate(fd, sizeof(twig_table_t)) == -1) { perror("twigd: shm"); return 1; }
    S.tab = mmap(NULL, sizeof(twig_table_t), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (S.tab == MAP_FAILED) { perror("twigd: mmap"); return 1; }
    memset(S.tab, 0, sizeof *S.tab);
    S.tab->proto = TWIG_PROTO;
    S.tab->guard_misses = S.default_guard;
    S.tab->magic = TWIG_TABLE_MAGIC;

    S.att = name_attach(NULL, S.name, 0);
    if (!S.att) { perror("twigd: name_attach"); shm_unlink(shm); return 1; }
    if (start_tick_timer(S.att->chid, tick_ms * 1000000ull) == -1) { perror("twigd: timer"); return 1; }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    S.cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    ev("\"ev\":\"twigd_start\",\"version\":\"%s\",\"proto\":%u,\"platform\":\"%s\",\"name\":\"%s\",\"pid\":%d,"
       "\"cycles_per_sec\":%" PRIu64 ",\"guard_misses\":%u,\"tick_ms\":%" PRIu64 ","
       "\"tail_risk_ppm\":%u,\"tail_min_windows\":%u,\"tail_k_milli\":%u,\"warmup_guard\":%u,\"miss_budget\":%u,"
       "\"euid\":%ld,\"ctl_gid\":%ld",
       TWIG_VERSION, TWIG_PROTO, TWIG_PLATFORM, S.name, getpid(), S.cps, S.default_guard, tick_ms,
       S.tail_risk_ppm, S.tail_min, S.tail_k_milli, S.warmup_guard, S.miss_budget, (long)geteuid(), S.ctl_gid);

    twig_rxmsg_t msg;
    struct _msg_info info;
    while (!S.stop) {
        rcvid_t rcvid = MsgReceive(S.att->chid, &msg, sizeof msg, &info);
        uint64_t now = twig_now_ns();
        atomic_store_explicit(&S.tab->heartbeat_ns, now, memory_order_relaxed);
        if (rcvid == -1) {
            if (errno == EINTR) continue;
            perror("twigd: MsgReceive");
            break;
        }
        if (rcvid == 0) {
            int slot = msg.pulse.value.sival_int;
            switch (msg.pulse.code) {
            case _PULSE_CODE_DISCONNECT:
                for (int i = 0; i < TWIG_MAX_CLIENTS; i++)
                    if (S.cl[i].active && S.cl[i].scoid == msg.pulse.scoid) client_down(i);
                ConnectDetach(msg.pulse.scoid);
                break;
            case TWIG_PULSE_WINDOW:
            case TWIG_PULSE_BREACH:
                if (slot >= 0 && slot < TWIG_MAX_CLIENTS && S.cl[slot].active &&
                    S.cl[slot].scoid == msg.pulse.scoid)
                    drain(slot, now);
                else {
                    /* Counted, not logged one by one: a flood of forged pulses
                     * must not be able to fill the ledger's storage. */
                    S.pulses_rejected++;
                    S.last_rejected_scoid = msg.pulse.scoid;
                }
                break;
            case TWIG_PULSE_TICK:
                if (S.pulses_rejected) {
                    ev("\"ev\":\"pulse_rejected\",\"count\":%" PRIu64 ",\"last_scoid\":%d",
                       S.pulses_rejected, S.last_rejected_scoid);
                    S.pulses_rejected = 0;
                }
                if (S.cmds_denied) {
                    ev("\"ev\":\"command_denied\",\"count\":%" PRIu64 ",\"last_pid\":%d,\"last_uid\":%ld",
                       S.cmds_denied, S.last_denied_pid, S.last_denied_uid);
                    S.cmds_denied = 0;
                }
                for (int i = 0; i < TWIG_MAX_CLIENTS; i++) if (S.cl[i].active) drain(i, now);
                exp_tick(now);
                break;
            default:
                break;
            }
            continue;
        }
        if (msg.hdr.type == _IO_CONNECT) { MsgReply(rcvid, EOK, NULL, 0); continue; }
        if (msg.hdr.type > _IO_BASE && msg.hdr.type <= _IO_MAX) { MsgError(rcvid, ENOSYS); continue; }
        switch (msg.hdr.type) {
        case TWIG_MSG_REGISTER:
            if (info.msglen < (ssize_t)sizeof msg.reg) { MsgError(rcvid, EBADMSG); break; }
            do_register(rcvid, &msg.reg, &info);
            break;
        case TWIG_MSG_SET: case TWIG_MSG_VALIDATE: case TWIG_MSG_START:
        case TWIG_MSG_ABORT: case TWIG_MSG_CLEAR: case TWIG_MSG_STATUS:
        case TWIG_MSG_CONFIG:
            if (info.msglen < (ssize_t)sizeof msg.cmd) { MsgError(rcvid, EBADMSG); break; }
            do_command(rcvid, &msg.cmd, &info);
            break;
        default:
            MsgError(rcvid, ENOSYS);
        }
    }

    ev("\"ev\":\"twigd_stop\"");
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++) if (S.cl[i].active) client_down(i);
    name_detach(S.att, 0);
    shm_unlink(shm);
    return 0;
}
