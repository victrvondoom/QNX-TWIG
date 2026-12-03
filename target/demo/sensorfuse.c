/*
 * sensorfuse — demo real-time loop for QNX-Twig.
 *
 * A SCHED_FIFO control loop (default 500 Hz) estimates the range to a lead
 * vehicle from a noisy radar with occasional multipath outliers. The filter
 * is a Twig flag, so it can be A/B tested live, at cycle boundaries, under a
 * deadline guardrail:
 *   filter       enum {ema, kalman, particle}   default ema
 *   pf_particles int  [64, 400000]              default 1000
 *   gate         bool (Kalman innovation gate)  default false
 *   ema_alpha    int  permille [10, 900]        default 150
 *   kf_q         int  accel density x10 [1,1000] default 40
 * Every tuning knob is a live flag: change it with twigctl set, or A/B it.
 * The scenario (noise, outliers) is set on the command line.
 * Quality metric reported per cycle: squared range error (m^2).
 *
 * sensorfuse -b BUDGET -H PCT measures the particle filter on THIS machine and
 * prints the particle count whose update takes about PCT % of the budget, so
 * a demo's "overruns the deadline" holds on any CPU (QEMU, board, laptop).
 *
 * usage: sensorfuse [-p prio] [-P period_us] [-b budget_us] [-w window] [-d seconds]
 *                   [-s seed] [-n noise_sd_m] [-o outlier_prob] | -H pct_of_budget
 */
#include <twig/twig.h>

#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { F_FILTER, F_PARTICLES, F_GATE, F_EMA_ALPHA, F_KF_Q };
enum { EMA, KALMAN, PARTICLE };
#define PF_MAX 400000

static const twig_decl_t FLAGS[] = {
    { .key = "filter", .type = TWIG_ENUM, .nvariants = 3, .def = EMA,
      .variants = { "ema", "kalman", "particle" } },
    { .key = "pf_particles", .type = TWIG_INT, .min = 64, .max = PF_MAX, .def = 1000 },
    { .key = "gate", .type = TWIG_BOOL, .def = 0 },
    { .key = "ema_alpha", .type = TWIG_INT, .min = 10, .max = 900, .def = 150 },
    { .key = "kf_q", .type = TWIG_INT, .min = 1, .max = 1000, .def = 40 },
};
#define NFLAGS (sizeof FLAGS / sizeof FLAGS[0])

static volatile sig_atomic_t stop;
static void on_signal(int s) { (void)s; stop = 1; }

/* xorshift64* + Box-Muller: deterministic, allocation-free noise. */
static uint64_t rng_s;
static double urand(void)
{
    rng_s ^= rng_s >> 12; rng_s ^= rng_s << 25; rng_s ^= rng_s >> 27;
    return (double)((rng_s * 2685821657736338717ull) >> 11) * (1.0 / 9007199254740992.0);
}
static double nrand(void)
{
    double u = urand(), v = urand();
    if (u < 1e-300) u = 1e-300;
    return sqrt(-2.0 * log(u)) * cos(6.283185307179586 * v);
}

/* ------------------------------------------------------------ filters -- */

static struct { double d; int init; } ema;
static struct { double d, v, P[2][2]; int init; } kf;
static struct { double d[PF_MAX], v[PF_MAX], w[PF_MAX], nd[PF_MAX], nv[PF_MAX]; int init, n; } pf;

static double noise_sd = 0.8, outlier_p = 0.02, R = 0.64;  /* -n, -o */

static double run_ema(double z, double alpha)
{
    if (!ema.init) { ema.d = z; ema.init = 1; }
    ema.d += alpha * (z - ema.d);
    return ema.d;
}

static double run_kalman(double z, double dt, int gate, double q)
{
    if (!kf.init) {
        kf.d = z; kf.v = 0;
        kf.P[0][0] = R; kf.P[0][1] = kf.P[1][0] = 0; kf.P[1][1] = 25;
        kf.init = 1;
    }
    kf.d += kf.v * dt;
    double p00 = kf.P[0][0] + dt * (kf.P[1][0] + kf.P[0][1]) + dt * dt * kf.P[1][1] + q * dt * dt * dt / 3;
    double p01 = kf.P[0][1] + dt * kf.P[1][1] + q * dt * dt / 2;
    double p11 = kf.P[1][1] + q * dt;
    double y = z - kf.d, s = p00 + R;
    if (gate && y * y > 9.0 * s) {          /* 3-sigma innovation gate */
        kf.P[0][0] = p00; kf.P[0][1] = kf.P[1][0] = p01; kf.P[1][1] = p11;
        return kf.d;
    }
    double k0 = p00 / s, k1 = p01 / s;
    kf.d += k0 * y; kf.v += k1 * y;
    kf.P[0][0] = (1 - k0) * p00; kf.P[0][1] = kf.P[1][0] = (1 - k0) * p01;
    kf.P[1][1] = p11 - k1 * p01;
    return kf.d;
}

static double run_particle(double z, double dt, int n)
{
    if (!pf.init || pf.n != n) {
        for (int i = 0; i < n; i++) { pf.d[i] = z + noise_sd * nrand(); pf.v[i] = 2.0 * nrand(); }
        pf.n = n; pf.init = 1;
    }
    double wsum = 0, est = 0;
    for (int i = 0; i < n; i++) {
        pf.v[i] += 0.6 * nrand();
        pf.d[i] += pf.v[i] * dt;
        double e = z - pf.d[i];
        /* heavy-tailed likelihood: tolerant to multipath outliers */
        pf.w[i] = exp(-0.5 * e * e / R) + 1e-3;
        wsum += pf.w[i];
    }
    for (int i = 0; i < n; i++) { pf.w[i] /= wsum; est += pf.w[i] * pf.d[i]; }
    double step = 1.0 / n, u = urand() * step, c = pf.w[0];
    for (int i = 0, j = 0; i < n; i++, u += step) {     /* systematic resampling */
        while (u > c && j < n - 1) c += pf.w[++j];
        pf.nd[i] = pf.d[j]; pf.nv[i] = pf.v[j];
    }
    memcpy(pf.d, pf.nd, sizeof(double) * n);
    memcpy(pf.v, pf.nv, sizeof(double) * n);
    return est;
}

static int cmp_u64(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return x < y ? -1 : x > y;
}

/* Median time of one particle-filter update at N0 particles, scaled. */
static long calibrate_particles(double pct, uint64_t budget_us)
{
    enum { REPS = 15, N0 = 2000 };
    uint64_t ns[REPS];
    volatile double sink = run_particle(50.0, 0.002, N0);      /* initialise */
    for (int r = 0; r < REPS; r++) {
        struct timespec a, b;
        clock_gettime(CLOCK_MONOTONIC, &a);
        sink += run_particle(50.0 + 0.1 * r, 0.002, N0);
        clock_gettime(CLOCK_MONOTONIC, &b);
        ns[r] = (uint64_t)(b.tv_sec - a.tv_sec) * 1000000000ull + (uint64_t)b.tv_nsec - (uint64_t)a.tv_nsec;
    }
    (void)sink;
    qsort(ns, REPS, sizeof ns[0], cmp_u64);
    double per = (double)(ns[REPS / 2] ? ns[REPS / 2] : 1) / N0;
    double n = pct / 100.0 * (double)budget_us * 1000.0 / per;
    fprintf(stderr, "{\"calibration\":\"sensorfuse\",\"ns_per_particle\":%.2f,\"budget_us\":%llu,"
                    "\"pct\":%.1f,\"particles\":%.0f}\n", per, (unsigned long long)budget_us, pct, n);
    return n < 64 ? 64 : n > PF_MAX ? PF_MAX : (long)n;
}

/* ---------------------------------------------------------------- main -- */

int main(int argc, char **argv)
{
    int prio = 50, opt;
    uint64_t period_us = 2000, budget_us = 300;
    uint32_t window = 50;
    double seconds = 0, cal_pct = -1;
    rng_s = 0x9E3779B97F4A7C15ull;
    while ((opt = getopt(argc, argv, "p:P:b:w:d:s:n:o:H:")) != -1) {
        switch (opt) {
        case 'p': prio = atoi(optarg); break;
        case 'P': period_us = strtoull(optarg, NULL, 10); break;
        case 'b': budget_us = strtoull(optarg, NULL, 10); break;
        case 'w': window = (uint32_t)strtoul(optarg, NULL, 10); break;
        case 'd': seconds = atof(optarg); break;
        case 's': rng_s = strtoull(optarg, NULL, 10) | 1u; break;
        case 'n': noise_sd = atof(optarg); break;
        case 'o': outlier_p = atof(optarg); break;
        case 'H': cal_pct = atof(optarg); break;
        default:
            fprintf(stderr, "usage: sensorfuse [-p prio] [-P period_us] [-b budget_us] [-w window] [-d s] [-s seed] [-n noise] [-o outlier_p] | -H pct_of_budget\n");
            return 2;
        }
    }

    if (noise_sd <= 0 || outlier_p < 0 || outlier_p > 1 || period_us == 0 || budget_us == 0) {
        fprintf(stderr, "sensorfuse: invalid parameters\n");
        return 2;
    }
    R = noise_sd * noise_sd;
    if (cal_pct >= 0) {
        printf("%ld\n", calibrate_particles(cal_pct, budget_us));
        return 0;
    }
    struct sched_param sp = { .sched_priority = prio };
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    if (rc) fprintf(stderr, "sensorfuse: SCHED_FIFO %d: %s (continuing)\n", prio, strerror(rc));

    twig_app_t app = {
        .app = "sensorfuse", .period_ns = period_us * 1000, .budget_ns = budget_us * 1000,
        .window_cycles = window, .nflags = NFLAGS, .flags = FLAGS,
    };
    twig_t *t = twig_open(&app);
    if (!t) { perror("sensorfuse: twig_open"); return 1; }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    const double dt = (double)period_us * 1e-6;
    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    double sim_t = 0;
    uint64_t cycles = 0, limit = seconds > 0 ? (uint64_t)(seconds / dt) : 0;
    printf("sensorfuse: running at %.0f Hz, budget %llu us, prio %d\n",
           1.0 / dt, (unsigned long long)budget_us, prio);
    fflush(stdout);

    while (!stop && (!limit || cycles < limit)) {
        if (twig_cycle_begin(t))             /* safe point: flags may change here only */
            ema.init = kf.init = pf.init = 0;  /* new variant starts from the next fix */

        /* lead vehicle: weaving range plus periodic hard braking */
        double truth = 40.0 + 12.0 * sin(0.35 * sim_t) - 8.0 * (fmod(sim_t, 20.0) > 15.0 ? fmod(sim_t, 20.0) - 15.0 : 0.0);
        double z = truth + noise_sd * nrand();
        if (urand() < outlier_p) z += 15.0 * noise_sd;       /* multipath outlier */

        double est;
        switch (twig_get(t, F_FILTER)) {
        case KALMAN:   est = run_kalman(z, dt, (int)twig_get(t, F_GATE), twig_get(t, F_KF_Q) / 10.0); break;
        case PARTICLE: est = run_particle(z, dt, (int)twig_get(t, F_PARTICLES)); break;
        default:       est = run_ema(z, twig_get(t, F_EMA_ALPHA) / 1000.0); break;
        }
        twig_metric(t, (est - truth) * (est - truth));

        twig_cycle_end(t);

        sim_t += dt;
        cycles++;
        next.tv_nsec += (long)(period_us * 1000);
        while (next.tv_nsec >= 1000000000L) { next.tv_nsec -= 1000000000L; next.tv_sec++; }
        while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) == EINTR && !stop) {}
    }
    if (twig_orphaned(t)) fprintf(stderr, "sensorfuse: twigd lost; ran on safe defaults\n");
    twig_close(t);
    return 0;
}
