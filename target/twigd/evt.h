/*
 * evt — measurement-based probabilistic WCET (MBPTA-style) for live use.
 *
 * Input: maxima of consecutive telemetry windows (block maxima of the
 * per-cycle execution time). By the Fisher–Tippett–Gnedenko theorem, block
 * maxima of a light-tailed i.i.d. process tend to a Gumbel distribution, the
 * model used in MBPTA practice. We fit it by the method of moments (closed
 * form, no iteration, bounded time) and test the independence assumption
 * with a Wald–Wolfowitz runs test before trusting the projection.
 *
 * Pure C99 + libm; no OS dependencies.
 */
#ifndef TWIG_EVT_H
#define TWIG_EVT_H

#include <stdint.h>

typedef struct {
    uint32_t n;
    double   mu, beta;            /* Gumbel location / scale, ns            */
    double   p_exceed;            /* P(window max > budget), point estimate */
    double   p_exceed_lo;         /* lower confidence bound (k sigma)       */
    double   pwcet_1e6, pwcet_1e9;/* window-max quantiles at 1e-6 / 1e-9    */
    double   runs_z;              /* runs-test z score                      */
    int      independent;         /* |runs_z| < 1.96                        */
    int      degenerate;          /* zero variance: p_exceed is 0 or 1      */
} twig_evt_t;

/* x: chronological window maxima (ns), n >= 4. Returns 0, or -1 if n < 4. */
/* k: one-sided confidence multiplier for p_exceed_lo (e.g. 1.0 ~ 84 %). */
int    twig_evt_fit(const double *x, uint32_t n, double budget_ns, double k, twig_evt_t *out);
double twig_evt_quantile(const twig_evt_t *g, double p_exceed);

#endif
