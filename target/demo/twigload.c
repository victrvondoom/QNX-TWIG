/*
 * twigload — controlled competing workload for QNX-Twig scenarios D and G.
 *
 *   burst mode (default): spin for BURST_US every INTERVAL_MS, at priority
 *   PRIO, optionally pinned to CPU, for SECONDS. Each burst's start is
 *   randomised by up to JITTER_MS so it does not phase-lock with the loop.
 *
 *   pulse mode (-m pulse): flood twigd with pulses on a connection of its
 *   own (IPC pressure). twigd rejects pulses from a connection that does not
 *   own a client slot, so this measures queue handling, not a bypass.
 *
 * usage: twigload [-m burst|pulse] [-p prio] [-b burst_us] [-i interval_ms]
 *                 [-j jitter_ms] [-c cpu] [-d seconds] [-r pulses_per_ms]
 */
#include <twig/twig.h>

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

static uint64_t now_ns(void) { return twig_now_ns(); }

static void sleep_until(uint64_t t)
{
    struct timespec ts = { (time_t)(t / 1000000000ull), (long)(t % 1000000000ull) };
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {}
}

int main(int argc, char **argv)
{
    const char *mode = "burst";
    int prio = 0, cpu = -1, opt;
    uint64_t burst_us = 3000, interval_ms = 50, jitter_ms = 0, rate = 50;
    double seconds = 5;
    while ((opt = getopt(argc, argv, "m:p:b:i:j:c:d:r:")) != -1) {
        switch (opt) {
        case 'm': mode = optarg; break;
        case 'p': prio = atoi(optarg); break;
        case 'b': burst_us = strtoull(optarg, NULL, 10); break;
        case 'i': interval_ms = strtoull(optarg, NULL, 10); break;
        case 'j': jitter_ms = strtoull(optarg, NULL, 10); break;
        case 'c': cpu = atoi(optarg); break;
        case 'd': seconds = atof(optarg); break;
        case 'r': rate = strtoull(optarg, NULL, 10); break;
        default:
            fprintf(stderr, "usage: twigload [-m burst|pulse] [-p prio] [-b burst_us] [-i interval_ms] "
                            "[-j jitter_ms] [-c cpu] [-d seconds] [-r pulses_per_ms]\n");
            return 2;
        }
    }
    if (cpu >= 0) {
#ifdef QNXSIM
        cpu_set_t set;
        CPU_ZERO(&set);
        CPU_SET(cpu, &set);
        if (sched_setaffinity(0, sizeof set, &set) == -1) perror("twigload: affinity");
#else
        if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)(1u << cpu)) == -1) perror("twigload: runmask");
#endif
    }
    if (prio > 0) {
        struct sched_param sp = { .sched_priority = prio };
        int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
        if (rc) fprintf(stderr, "twigload: SCHED_FIFO %d: %s (continuing)\n", prio, strerror(rc));
    }
    uint64_t end = now_ns() + (uint64_t)(seconds * 1e9), bursts = 0, sent = 0, eagain = 0;
    unsigned seed = 12345;

    if (!strcmp(mode, "pulse")) {
        int coid = twig_connect(NULL);
        if (coid == -1) { perror("twigload: twigd not reachable"); return 1; }
        uint64_t t = now_ns();
        while (t < end) {
            for (uint64_t k = 0; k < rate; k++) {
                if (MsgSendPulse(coid, -1, TWIG_PULSE_WINDOW, 0) == -1) {
                    if (errno == EAGAIN) eagain++;
                    else { perror("twigload: pulse"); goto done; }
                } else sent++;
            }
            t += 1000000ull;
            sleep_until(t);
        }
done:
        printf("{\"load\":\"pulse\",\"sent\":%llu,\"eagain\":%llu}\n",
               (unsigned long long)sent, (unsigned long long)eagain);
        return 0;
    }

    uint64_t t = now_ns();
    while (t < end) {
        uint64_t j = jitter_ms ? (uint64_t)(rand_r(&seed) % (unsigned)(jitter_ms + 1)) * 1000000ull : 0;
        sleep_until(t + j);
        uint64_t s = now_ns();
        while (now_ns() - s < burst_us * 1000ull) {}
        bursts++;
        t += interval_ms * 1000000ull;
    }
    printf("{\"load\":\"burst\",\"bursts\":%llu,\"burst_us\":%llu,\"interval_ms\":%llu}\n",
           (unsigned long long)bursts, (unsigned long long)burst_us, (unsigned long long)interval_ms);
    return 0;
}
