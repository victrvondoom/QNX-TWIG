/* Golden-vector test for twigd/evt.c. Portable C: built for QNX by
 * `make -C target test` (run it on the target) and for Linux by
 * `make -C target PLATFORM=linux-sim check`. host/tests/test_evt_c.py runs the
 * Linux build and checks every printed number against the Python twin
 * (host/twig/evt.py). Prints one JSON line per case; exits non-zero on failure. */
#include "../twigd/evt.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>

static const double GUMBEL[] = {   /* mu=100000, beta=5000, seed 11 (host/tests) */
#include "evt_vectors.inc"
};

static void dump(const char *name, const twig_evt_t *g)
{
    printf("{\"case\":\"%s\",\"n\":%u,\"mu\":%.6f,\"beta\":%.6f,\"p_exceed\":%.9e,\"p_exceed_lo\":%.9e,"
           "\"pwcet_1e9\":%.6f,\"runs_z\":%.6f,\"r1\":%.9f,\"xi\":%.9f,\"independent\":%d,\"status\":\"%s\"}\n",
           name, g->n, g->mu, g->beta, g->p_exceed, g->p_exceed_lo, g->pwcet_1e9, g->runs_z, g->r1, g->xi,
           g->independent, twig_evt_status_name(g->status));
}

/* Deterministic uniform(0,1) stream, identical in host/tests/test_evt_c.py. */
static double lcg(uint64_t *s)
{
    *s = *s * 6364136223846793005ull + 1442695040888963407ull;
    return ((double)(*s >> 11) + 0.5) / 9007199254740992.0;
}

int main(void)
{
    twig_evt_t g;
    int fails = 0;
    unsigned n = sizeof GUMBEL / sizeof GUMBEL[0];
    twig_evt_fit(GUMBEL, n, 140000.0, 1.0, &g);
    dump("gumbel", &g);
    fails += !(fabs(g.mu - 100000) < 3000 && fabs(g.beta - 5000) < 1500 && g.status == TWIG_EVT_OK);

    double ramp[40];
    for (int i = 0; i < 40; i++) ramp[i] = 50000 + 1000.0 * i;    /* drifting: dependent */
    twig_evt_fit(ramp, 40, 140000.0, 1.0, &g);
    dump("ramp", &g);
    fails += g.independent != 0 || g.status != TWIG_EVT_DEPENDENT;

    /* Pareto(alpha = 2) maxima: xi = 0.5, heavy tail -> predictive layer stands down. */
    double par[64];
    uint64_t s = 7;
    for (int i = 0; i < 64; i++) par[i] = 100000.0 * pow(lcg(&s), -1.0 / 2.0);
    twig_evt_fit(par, 64, 1e7, 1.0, &g);
    dump("pareto2", &g);
    fails += g.status != TWIG_EVT_HEAVY_TAIL;

    /* AR(1), phi = 0.8: strongly autocorrelated -> dependent. */
    double ar[64], a = 0;
    s = 99;
    for (int i = 0; i < 64; i++) { a = 0.8 * a + (lcg(&s) - 0.5) * 20000.0; ar[i] = 200000.0 + a; }
    twig_evt_fit(ar, 64, 1e7, 1.0, &g);
    dump("ar1", &g);
    fails += g.status != TWIG_EVT_DEPENDENT;

    double flat[8] = { 7, 7, 7, 7, 7, 7, 7, 7 };
    twig_evt_fit(flat, 8, 6.0, 1.0, &g);
    dump("flat", &g);
    fails += !(g.degenerate && g.p_exceed == 1.0 && g.status == TWIG_EVT_DEGENERATE);

    fails += twig_evt_fit(flat, 3, 1.0, 1.0, &g) != -1;
    printf("{\"fails\":%d}\n", fails);
    return fails != 0;
}
