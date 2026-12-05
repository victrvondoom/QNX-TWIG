/*
 * ecu_thermal — simulated software-defined-vehicle ECU workload for QNX-Twig.
 *
 * A periodic battery thermal-management loop (default 100 Hz, 2 ms compute
 * budget). It controls NOTHING real: the battery pack, drive cycle and
 * coolant fan are a small simulated plant inside this process. It exists to
 * give QNX-Twig a realistic periodic embedded workload with an optional,
 * heavier feature whose rollout must be protected:
 *
 *   ctl          enum {pid, mpc}       default pid  — "mpc" is the optional
 *                                                     model-predictive cooling feature
 *   mpc_horizon  int  [4, 2000000]     default 32   — MPC cost grows linearly with it
 *   fan_curve    enum {eco, std, boost} default std
 *   telemetry    bool                  default false (extra per-cycle statistics)
 *
 * Quality metric per cycle: squared cell-temperature error (K^2) plus a small
 * fan-energy term. Lower is better.
 *
 * Fault-injection options (scenario E): -T ALPHA makes the MPC solver's work
 * per cycle heavy-tailed (Pareto, shape ALPHA), modelling data-dependent
 * re-solves. -c CPU pins the loop to one CPU so a competing load (twigload)
 * on the same CPU really interferes (scenario D).
 *
 * At exit it prints one JSON line with cycle-boundary evidence (scenario I):
 * how often twigd published a new generation in the middle of a cycle, and
 * how often the application's view changed in the middle of a cycle (must be 0),
 * plus the fallback record if twigd was lost (scenario F).
 *
 * ecu_thermal -H PCT measures the MPC cost on THIS machine and prints the
 * horizon whose compute takes about PCT % of the budget, then exits. Test
 * scenarios use it so that "overruns the budget" means the same thing on a
 * fast CI runner, a slow VM or a QNX board (absolute horizons do not).
 *
 * usage: ecu_thermal [-p prio] [-P period_us] [-b budget_us] [-w window] [-d seconds]
 *                    [-s seed] [-T pareto_alpha] [-c cpu]
 */
#include <twig/twig.h>

#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

#ifdef QNXSIM
#define PLATFORM "linux-sim"
#else
#define PLATFORM "qnx"
#endif

enum { F_CTL, F_HORIZON, F_FAN, F_TELEM };
enum { CTL_PID, CTL_MPC };
#define NCAND 32                      /* candidate fan duties tried by MPC */

static const twig_decl_t FLAGS[] = {
    { .key = "ctl", .type = TWIG_ENUM, .nvariants = 2, .def = CTL_PID, .variants = { "pid", "mpc" } },
    { .key = "mpc_horizon", .type = TWIG_INT, .min = 4, .max = 2000000, .def = 32 },
    { .key = "fan_curve", .type = TWIG_ENUM, .nvariants = 3, .def = 1, .variants = { "eco", "std", "boost" } },
    { .key = "telemetry", .type = TWIG_BOOL, .def = 0 },
};
#define NFLAGS (sizeof FLAGS / sizeof FLAGS[0])
_Static_assert(NFLAGS == F_TELEM + 1, "FLAGS must have one entry per flag index");

static volatile sig_atomic_t stop;
static void on_signal(int s) { (void)s; stop = 1; }

static uint64_t rng_s = 0x2545F4914F6CDD1Dull;
static double urand(void)
{
    rng_s ^= rng_s >> 12; rng_s ^= rng_s << 25; rng_s ^= rng_s >> 27;
    return (double)((rng_s * 2685821657736338717ull) >> 11) * (1.0 / 9007199254740992.0);
}

/* ------------------------------------------------------------- plant ---- */
/* Battery pack: lumped thermal mass, Joule heating from the drive current,
 * fan-driven convection to ambient. */
static const double C_TH = 1500.0, R_INT = 0.012, K_FAN = 55.0, K_PASSIVE = 4.0, T_AMB = 32.0, T_SET = 30.0;

static double plant_step(double T, double I, double u, double dt)
{
    double q = I * I * R_INT - (K_PASSIVE + K_FAN * u) * (T - T_AMB + 8.0);   /* chiller at amb-8 */
    return T + q * dt / C_TH;
}

static double drive_current(double t)
{
    /* urban drive cycle: base load, acceleration pulses, regen dips */
    double I = 60.0 + 40.0 * sin(0.21 * t) + (fmod(t, 23.0) < 4.0 ? 140.0 : 0.0);
    return I + 6.0 * (urand() - 0.5);
}

/* --------------------------------------------------------- controllers -- */
static struct { double integ, prev; int init; } pid;

static double run_pid(double T, double dt, double gain)
{
    double e = T - T_SET;
    if (!pid.init) { pid.prev = e; pid.integ = 0; pid.init = 1; }
    pid.integ += e * dt;
    if (pid.integ > 50) pid.integ = 50;
    if (pid.integ < -50) pid.integ = -50;
    double u = gain * (0.8 * e + 0.05 * pid.integ + 0.3 * (e - pid.prev) / dt);
    pid.prev = e;
    return u < 0 ? 0 : u > 1 ? 1 : u;
}

/* Model-predictive cooling: try NCAND fan duties, simulate the plant over the
 * horizon with the current load, keep the cheapest. Work = NCAND * horizon
 * plant steps (times a heavy-tailed factor with -T). */
static double run_mpc(double T, double I, double dt, int horizon, double work_scale, double gain)
{
    double best = 1e300, best_u = 0;
    int h = (int)((double)horizon * work_scale);
    for (int c = 0; c < NCAND; c++) {
        double u = (double)c / (NCAND - 1), x = T, cost = 0;
        for (int k = 0; k < h; k++) {
            x = plant_step(x, I, u, dt);
            cost += (x - T_SET) * (x - T_SET);
        }
        cost = cost / (h ? h : 1) + 0.02 * u * u / gain;
        if (cost < best) { best = cost; best_u = u; }
    }
    return best_u;
}

static int cmp_u64(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return x < y ? -1 : x > y;
}

/* Median wall time of run_mpc at a fixed horizon, scaled to PCT % of the budget. */
static long calibrate_horizon(double pct, uint64_t budget_us)
{
    enum { REPS = 15, H0 = 1000 };
    uint64_t ns[REPS];
    volatile double sink = 0;
    for (int r = 0; r < REPS; r++) {
        struct timespec a, b;
        clock_gettime(CLOCK_MONOTONIC, &a);
        sink += run_mpc(31.5, 30.0, 0.01, H0, 1.0, 1.0);
        clock_gettime(CLOCK_MONOTONIC, &b);
        ns[r] = (uint64_t)(b.tv_sec - a.tv_sec) * 1000000000ull + (uint64_t)b.tv_nsec - (uint64_t)a.tv_nsec;
    }
    (void)sink;
    qsort(ns, REPS, sizeof ns[0], cmp_u64);
    double per_unit = (double)(ns[REPS / 2] ? ns[REPS / 2] : 1) / H0;
    double h = pct / 100.0 * (double)budget_us * 1000.0 / per_unit;
    fprintf(stderr, "{\"calibration\":\"ecu_thermal\",\"platform\":\"%s\",\"ns_per_horizon\":%.2f,"
                    "\"budget_us\":%" PRIu64 ",\"pct\":%.1f,\"horizon\":%.0f}\n",
            PLATFORM, per_unit, budget_us, pct, h);
    return h < 4 ? 4 : h > 2000000 ? 2000000 : (long)h;
}

static void pin_cpu(int cpu)
{
    if (cpu < 0) return;
#ifdef QNXSIM
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    if (sched_setaffinity(0, sizeof set, &set) == -1) perror("ecu_thermal: affinity");
#else
    if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)(1u << cpu)) == -1) perror("ecu_thermal: runmask");
#endif
}

/* ---------------------------------------------------------------- main -- */
int main(int argc, char **argv)
{
    int prio = 40, opt, cpu = -1;
    uint64_t period_us = 10000, budget_us = 2000;
    uint32_t window = 20;
    double seconds = 0, alpha = 0, cal_pct = -1;
    while ((opt = getopt(argc, argv, "p:P:b:w:d:s:T:c:H:")) != -1) {
        switch (opt) {
        case 'p': prio = atoi(optarg); break;
        case 'P': period_us = strtoull(optarg, NULL, 10); break;
        case 'b': budget_us = strtoull(optarg, NULL, 10); break;
        case 'w': window = (uint32_t)strtoul(optarg, NULL, 10); break;
        case 'd': seconds = atof(optarg); break;
        case 's': rng_s = strtoull(optarg, NULL, 10) | 1u; break;
        case 'T': alpha = atof(optarg); break;
        case 'c': cpu = atoi(optarg); break;
        case 'H': cal_pct = atof(optarg); break;
        default:
            fprintf(stderr, "usage: ecu_thermal [-p prio] [-P period_us] [-b budget_us] [-w window] "
                            "[-d s] [-s seed] [-T pareto_alpha] [-c cpu] | -H pct_of_budget\n");
            return 2;
        }
    }
    if (period_us == 0 || budget_us == 0 || budget_us > period_us || window == 0 || (alpha != 0 && alpha <= 1.0)) {
        fprintf(stderr, "ecu_thermal: need 0 < budget <= period, window > 0, alpha > 1\n");
        return 2;
    }
    if (cal_pct >= 0) {
        pin_cpu(cpu);
        printf("%ld\n", calibrate_horizon(cal_pct, budget_us));
        return 0;
    }
    pin_cpu(cpu);
    struct sched_param sp = { .sched_priority = prio };
    int rc = prio > 0 ? pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) : 0;
    if (rc) fprintf(stderr, "ecu_thermal: SCHED_FIFO %d: %s (continuing)\n", prio, strerror(rc));

    twig_app_t app = { .app = "ecu_thermal", .period_ns = period_us * 1000, .budget_ns = budget_us * 1000,
                       .window_cycles = window, .nflags = NFLAGS, .flags = FLAGS };
    twig_t *t = twig_open(&app);
    if (!t) { perror("ecu_thermal: twig_open"); return 1; }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    const double dt = (double)period_us * 1e-6;
    double T = 31.5, sim_t = 0, msum = 0;
    uint64_t cycles = 0, limit = seconds > 0 ? (uint64_t)(seconds / dt) : 0;
    uint64_t gen_changes = 0, published_mid = 0, view_mid = 0, fallback_cycle = 0, mpc_cycles = 0;
    int fallback_defaults = -1;
    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    printf("ecu_thermal: %s, %.0f Hz, budget %llu us, prio %d\n", PLATFORM, 1.0 / dt,
           (unsigned long long)budget_us, prio);
    fflush(stdout);

    while (!stop && (!limit || cycles < limit)) {
        if (twig_cycle_begin(t)) {                  /* safe point */
            gen_changes++;
            pid.init = 0;
            if (twig_orphaned(t) && !fallback_cycle) {
                fallback_cycle = cycles;
                fallback_defaults = 1;
                for (unsigned i = 0; i < NFLAGS; i++)
                    if (twig_get(t, i) != FLAGS[i].def) fallback_defaults = 0;
            }
        }
        /* The application's view of every flag for this whole cycle. */
        uint32_t g0 = twig_generation(t), pub0 = twig_published_generation(t);
        int64_t view0[NFLAGS] = {0};
        for (unsigned i = 0; i < NFLAGS; i++) view0[i] = twig_get(t, i);

        double I = drive_current(sim_t);
        double gain = view0[F_FAN] == 0 ? 0.6 : view0[F_FAN] == 2 ? 1.6 : 1.0, u;
        if (view0[F_CTL] == CTL_MPC) {
            double scale = 1.0;
            if (alpha > 0) {                        /* heavy-tailed solver effort */
                double x = pow(1.0 - urand(), -1.0 / alpha);
                scale = x > 40.0 ? 40.0 : x;
            }
            u = run_mpc(T, I, dt, (int)view0[F_HORIZON], scale, gain);
            mpc_cycles++;
        } else {
            u = run_pid(T, dt, gain);
        }
        T = plant_step(T, I, u, dt);
        double m = (T - T_SET) * (T - T_SET) + 0.05 * u * u;
        twig_metric(t, m);
        msum += m;
        if (view0[F_TELEM]) {                       /* optional telemetry feature: cheap */
            static double ewma;
            ewma = 0.99 * ewma + 0.01 * m;
        }

        /* Cycle-boundary evidence: twigd may publish at any time, but the
         * application's view must not move until the next safe point. */
        if (twig_published_generation(t) != pub0) published_mid++;
        int changed = twig_generation(t) != g0;
        for (unsigned i = 0; i < NFLAGS && !changed; i++) changed = twig_get(t, i) != view0[i];
        view_mid += (uint64_t)changed;

        twig_cycle_end(t);
        sim_t += dt;
        cycles++;
        next.tv_nsec += (long)(period_us * 1000);
        while (next.tv_nsec >= 1000000000L) { next.tv_nsec -= 1000000000L; next.tv_sec++; }
        while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) == EINTR && !stop) {}
    }
    printf("{\"app\":\"ecu_thermal\",\"platform\":\"%s\",\"cycles\":%llu,\"mpc_cycles\":%llu,"
           "\"safe_point_changes\":%llu,\"published_mid_cycle\":%llu,\"view_changed_mid_cycle\":%llu,"
           "\"orphaned\":%d,\"fallback\":{\"cycle\":%llu,\"values_are_defaults\":%d},"
           "\"metric_mean\":%.6g,\"final_temp_c\":%.3f}\n",
           PLATFORM, (unsigned long long)cycles, (unsigned long long)mpc_cycles,
           (unsigned long long)gen_changes, (unsigned long long)published_mid, (unsigned long long)view_mid,
           twig_orphaned(t), (unsigned long long)fallback_cycle, fallback_defaults,
           cycles ? msum / (double)cycles : 0.0, T);
    if (twig_orphaned(t)) fprintf(stderr, "ecu_thermal: twigd lost; ran on declared safe defaults\n");
    twig_close(t);
    return 0;
}
