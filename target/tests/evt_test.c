/* Golden-vector test for twigd/evt.c. Plain C: `make -C target test` builds
 * and runs it on QNX; the same vectors are checked against the Python twin
 * (host/twig/evt.py) in host/tests/test_evt.py. Prints one JSON line per case. */
#include "../twigd/evt.h"

#include <math.h>
#include <stdio.h>

static const double GUMBEL[] = {   /* mu=100000, beta=5000, seed 11 (host/tests) */
#include "evt_vectors.inc"
};

int main(void)
{
    twig_evt_t g;
    int fails = 0;
    unsigned n = sizeof GUMBEL / sizeof GUMBEL[0];
    twig_evt_fit(GUMBEL, n, 140000.0, 1.0, &g);
    printf("{\"case\":\"gumbel\",\"n\":%u,\"mu\":%.6f,\"beta\":%.6f,\"p_exceed\":%.9e,\"p_exceed_lo\":%.9e,\"pwcet_1e9\":%.6f,\"runs_z\":%.6f,\"independent\":%d}\n",
           g.n, g.mu, g.beta, g.p_exceed, g.p_exceed_lo, g.pwcet_1e9, g.runs_z, g.independent);
    fails += !(fabs(g.mu - 100000) < 3000 && fabs(g.beta - 5000) < 1500 && g.independent);

    double ramp[40];
    for (int i = 0; i < 40; i++) ramp[i] = 50000 + 1000.0 * i;    /* drifting: dependent */
    twig_evt_fit(ramp, 40, 140000.0, 1.0, &g);
    printf("{\"case\":\"ramp\",\"runs_z\":%.6f,\"independent\":%d}\n", g.runs_z, g.independent);
    fails += g.independent != 0;

    double flat[8] = { 7, 7, 7, 7, 7, 7, 7, 7 };
    twig_evt_fit(flat, 8, 6.0, 1.0, &g);
    printf("{\"case\":\"flat\",\"degenerate\":%d,\"p_exceed\":%g}\n", g.degenerate, g.p_exceed);
    fails += !(g.degenerate && g.p_exceed == 1.0);

    fails += twig_evt_fit(flat, 3, 1.0, 1.0, &g) != -1;
    printf("{\"fails\":%d}\n", fails);
    return fails != 0;
}
