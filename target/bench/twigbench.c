/*
 * twigbench — produces the numbers QNX-Twig claims, on the QNX target itself.
 * Requires a running twigd (started with the default name or $TWIG_NAME).
 *
 *   1. safe-point overhead : cost of twig_cycle_begin()+twig_cycle_end() per
 *                            cycle, ClockCycles()-timed, window publishes included
 *   2. control RTT         : MsgSend/MsgReply round trip to twigd (STATUS)
 *   3. rollback            : a variant that overruns its deadline is switched on
 *                            from a normal-priority thread; we count cycles and
 *                            microseconds until the RT loop runs the safe value
 *                            again — detection, decision and delivery all inside
 *                            the QNX target, no host in the loop.
 *
 * usage: twigbench [-n overhead_iters] [-r rtt_iters] [-t rollback_trials]
 *                  [-p prio] [-o results.json] [-P period_us] [-B budget_us]
 *                  [-X burn_us] [-w window]
 */
#include <twig/twig.h>

#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

/* Loop shape, all overridable: -P period_us -B budget_us -X burn_us -w window */
static uint64_t PERIOD_NS = 1000000ull, BUDGET_NS = 200000ull, BURN_NS = 400000ull;
static uint32_t WINDOW = 50;

static const twig_decl_t FLAGS[] = { { .key = "bench_burn", .type = TWIG_BOOL, .def = 0 } };

#ifdef QNXSIM
#define TWIG_PLATFORM "linux-sim"   /* NOT QNX: numbers are not QNX evidence */
#else
#define TWIG_PLATFORM "qnx"
#endif

static uint64_t cps;
static uint64_t c2ns(uint64_t c) { return (c / cps) * 1000000000ull + ((c % cps) * 1000000000ull) / cps; }

static int cmp_u64(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return x < y ? -1 : x > y;
}
static uint64_t pct(uint64_t *v, size_t n, double q)
{
    if (!n) return 0;
    size_t i = (size_t)(q * (double)(n - 1) + 0.5);
    return v[i < n ? i : n - 1];
}

/* ------------------------------------------------------ rollback trial -- */

static struct {
    _Atomic int      running;
    _Atomic uint32_t on_cycle;          /* cycle index when burn observed  */
    _Atomic uint64_t on_cyc;
    _Atomic uint32_t off_cycle;         /* cycle index when safe value back */
    _Atomic uint64_t off_cyc;
    _Atomic uint32_t misses;
} T;

static int coid;

static int command(uint16_t type, const char *key, int64_t value)
{
    twig_msg_cmd_t m;
    twig_reply_cmd_t r;
    memset(&m, 0, sizeof m);
    m.hdr.type = type;
    snprintf(m.key, sizeof m.key, "%s", key);
    m.value = value;
    return twig_command(coid, &m, &r);
}

static void sleep_ms(long ms)
{
    struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };
    nanosleep(&ts, NULL);
}

static uint64_t *rb_cycles, *rb_us;
static int rb_n, rb_trials, rb_failed;

static void *controller(void *arg)
{
    (void)arg;
    sleep_ms(200);
    for (int i = 0; i < rb_trials; i++) {
        atomic_store(&T.on_cycle, 0);
        atomic_store(&T.off_cycle, 0);
        atomic_store(&T.misses, 0);
        command(TWIG_MSG_CLEAR, "bench_burn", 0);
        if (command(TWIG_MSG_SET, "bench_burn", 1) == -1) { rb_failed++; continue; }
        int ok = 0;
        for (int w = 0; w < 2000; w++) {               /* up to 2 s */
            if (atomic_load(&T.off_cycle)) { ok = 1; break; }
            sleep_ms(1);
        }
        if (ok && atomic_load(&T.on_cycle)) {
            rb_cycles[rb_n] = atomic_load(&T.off_cycle) - atomic_load(&T.on_cycle);
            rb_us[rb_n] = c2ns(atomic_load(&T.off_cyc) - atomic_load(&T.on_cyc)) / 1000;
            rb_n++;
        } else {
            rb_failed++;
            command(TWIG_MSG_CLEAR, "bench_burn", 0);
            command(TWIG_MSG_SET, "bench_burn", 0);
        }
        sleep_ms(100);
    }
    atomic_store(&T.running, 0);
    return NULL;
}

static void spin_ns(uint64_t ns)
{
    uint64_t start = ClockCycles(), lim = ns * cps / 1000000000ull;
    while (ClockCycles() - start < lim) {}
}

/* ---------------------------------------------------------------- main -- */

int main(int argc, char **argv)
{
    long n_over = 200000, n_rtt = 10000;
    int prio = 50, opt;
    const char *out = "/tmp/twigbench.json";
    rb_trials = 50;
    while ((opt = getopt(argc, argv, "n:r:t:p:o:P:B:X:w:")) != -1) {
        switch (opt) {
        case 'n': n_over = atol(optarg); break;
        case 'r': n_rtt = atol(optarg); break;
        case 't': rb_trials = atoi(optarg); break;
        case 'p': prio = atoi(optarg); break;
        case 'o': out = optarg; break;
        case 'P': PERIOD_NS = strtoull(optarg, NULL, 10) * 1000ull; break;
        case 'B': BUDGET_NS = strtoull(optarg, NULL, 10) * 1000ull; break;
        case 'X': BURN_NS = strtoull(optarg, NULL, 10) * 1000ull; break;
        case 'w': WINDOW = (uint32_t)strtoul(optarg, NULL, 10); break;
        default:
            fprintf(stderr, "usage: twigbench [-n iters] [-r rtt_iters] [-t trials] [-p prio] [-o file]\n");
            return 2;
        }
    }
    if (n_over < 1 || n_rtt < 1 || rb_trials < 1 || !PERIOD_NS || !BUDGET_NS ||
        BUDGET_NS > PERIOD_NS || BURN_NS <= BUDGET_NS || BURN_NS >= PERIOD_NS || !WINDOW) {
        fprintf(stderr, "twigbench: need 0 < budget < burn < period and window > 0\n");
        return 2;
    }
    cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;

    coid = twig_connect(NULL);
    if (coid == -1) { perror("twigbench: twigd not reachable"); return 1; }
    command(TWIG_MSG_CLEAR, "bench_burn", 0);

    struct sched_param sp = { .sched_priority = prio };
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    if (rc) fprintf(stderr, "twigbench: SCHED_FIFO %d: %s\n", prio, strerror(rc));

    twig_app_t app = { .app = "twigbench", .period_ns = PERIOD_NS, .budget_ns = BUDGET_NS,
                       .window_cycles = WINDOW, .nflags = 1, .flags = FLAGS };
    twig_t *t = twig_open(&app);
    if (!t) { perror("twigbench: twig_open"); return 1; }

    /* 1. safe-point overhead */
    uint64_t *ov = malloc(sizeof(uint64_t) * (size_t)n_over);
    uint64_t *rtt = malloc(sizeof(uint64_t) * (size_t)n_rtt);
    rb_cycles = calloc((size_t)rb_trials, sizeof(uint64_t));
    rb_us = calloc((size_t)rb_trials, sizeof(uint64_t));
    if (!ov || !rtt || !rb_cycles || !rb_us) { perror("twigbench: malloc"); return 1; }
    for (long i = 0; i < n_over; i++) {
        uint64_t a = ClockCycles();
        twig_cycle_begin(t);
        twig_cycle_end(t);
        ov[i] = c2ns(ClockCycles() - a);
    }
    qsort(ov, (size_t)n_over, sizeof *ov, cmp_u64);

    /* 2. MsgSend round trip */
    for (long i = 0; i < n_rtt; i++) {
        uint64_t a = ClockCycles();
        command(TWIG_MSG_STATUS, "", 0);
        rtt[i] = c2ns(ClockCycles() - a);
    }
    qsort(rtt, (size_t)n_rtt, sizeof *rtt, cmp_u64);

    /* 3. rollback under a real periodic SCHED_FIFO loop */
    atomic_store(&T.running, 1);
    pthread_t th;
    pthread_attr_t at;
    pthread_attr_init(&at);
    pthread_attr_setinheritsched(&at, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&at, SCHED_OTHER);
    struct sched_param lp = { .sched_priority = 10 };
    pthread_attr_setschedparam(&at, &lp);
    if (pthread_create(&th, &at, controller, NULL) != 0 &&      /* e.g. Linux: SCHED_OTHER needs prio 0 */
        pthread_create(&th, NULL, controller, NULL) != 0) { perror("pthread_create"); return 1; }

    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    uint32_t cycle = 0;
    int burning = 0;
    while (atomic_load(&T.running)) {
        cycle++;
        if (twig_cycle_begin(t)) {
            int b = (int)twig_get(t, 0);
            uint64_t now = ClockCycles();
            if (b && !burning && !atomic_load(&T.on_cycle)) {
                atomic_store(&T.on_cyc, now);
                atomic_store(&T.on_cycle, cycle);
            } else if (!b && burning && atomic_load(&T.on_cycle) && !atomic_load(&T.off_cycle)) {
                atomic_store(&T.off_cyc, now);
                atomic_store(&T.off_cycle, cycle);
            }
            burning = b;
        }
        if (burning) spin_ns(BURN_NS);
        twig_cycle_end(t);
        next.tv_nsec += (long)PERIOD_NS;
        while (next.tv_nsec >= 1000000000L) { next.tv_nsec -= 1000000000L; next.tv_sec++; }
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
    }
    pthread_join(th, NULL);
    qsort(rb_cycles, (size_t)rb_n, sizeof(uint64_t), cmp_u64);
    qsort(rb_us, (size_t)rb_n, sizeof(uint64_t), cmp_u64);
    command(TWIG_MSG_CLEAR, "bench_burn", 0);

    twig_reply_cmd_t st;
    twig_msg_cmd_t sm;
    memset(&sm, 0, sizeof sm);
    sm.hdr.type = TWIG_MSG_STATUS;
    twig_command(coid, &sm, &st);

    struct utsname u;
    uname(&u);
    FILE *f = strcmp(out, "-") ? fopen(out, "w") : stdout;
    if (!f) f = stdout;
    fprintf(f,
        "{\"bench\":\"twigbench\",\"platform\":\"" TWIG_PLATFORM "\",\"version\":\"%s\",\"os\":\"%s %s\",\"machine\":\"%s\","
        "\"cycles_per_sec\":%" PRIu64 ",\"prio\":%d,\n"
        " \"safepoint_overhead_ns\":{\"n\":%ld,\"p50\":%" PRIu64 ",\"p99\":%" PRIu64
        ",\"p999\":%" PRIu64 ",\"max\":%" PRIu64 "},\n"
        " \"msgsend_rtt_ns\":{\"n\":%ld,\"p50\":%" PRIu64 ",\"p99\":%" PRIu64 ",\"max\":%" PRIu64 "},\n"
        " \"rollback\":{\"trials\":%d,\"ok\":%d,\"failed\":%d,\"period_us\":%llu,\"budget_us\":%llu,"
        "\"burn_us\":%llu,\"cycles\":{\"p50\":%" PRIu64 ",\"max\":%" PRIu64 "},"
        "\"us\":{\"p50\":%" PRIu64 ",\"p99\":%" PRIu64 ",\"max\":%" PRIu64 "}},\n"
        " \"orphaned\":%d}\n",
        TWIG_VERSION, u.sysname, u.release, u.machine, cps, prio,
        n_over, pct(ov, n_over, .5), pct(ov, n_over, .99), pct(ov, n_over, .999), ov[n_over - 1],
        n_rtt, pct(rtt, n_rtt, .5), pct(rtt, n_rtt, .99), rtt[n_rtt - 1],
        rb_trials, rb_n, rb_failed, (unsigned long long)(PERIOD_NS / 1000),
        (unsigned long long)(BUDGET_NS / 1000), (unsigned long long)(BURN_NS / 1000),
        pct(rb_cycles, rb_n, .5), rb_n ? rb_cycles[rb_n - 1] : 0,
        pct(rb_us, rb_n, .5), pct(rb_us, rb_n, .99), rb_n ? rb_us[rb_n - 1] : 0,
        twig_orphaned(t));
    if (f != stdout) { fclose(f); printf("twigbench: results in %s\n", out); }
    twig_close(t);
    return rb_failed ? 1 : 0;
}
