/*
 * evt — predictive tail-risk early warning for the guardrail.
 *
 * A Gumbel (extreme-value) fit to recent window maxima estimates how likely
 * the next window is to exceed the budget. It is an EARLY WARNING, not a
 * certified WCET bound: it never replaces the deterministic miss-count guard
 * in twigd, it may only roll back earlier, and only when its own model checks
 * pass. The 1e-6 / 1e-9 quantiles it reports (pwcet_1e6 / pwcet_1e9; the
 * names are kept for ledger compatibility) are extrapolations far beyond the
 * <= 64 maxima the fit sees, valid only if the model's assumptions hold.
 *
 * Input: maxima of consecutive telemetry windows (block maxima of per-cycle
 * execution time). For light-tailed, independent cycle times, block maxima
 * tend to a Gumbel distribution, which is fitted by the method of moments
 * (closed form, bounded time, no allocation).
 *
 * Model checks (all must pass for status == TWIG_EVT_OK):
 *   - independence: Wald–Wolfowitz runs test above/below the median AND the
 *     lag-1 autocorrelation r1 within 2/sqrt(n). Both are weak tests on short
 *     samples: passing them does not prove independence.
 *   - light tail: the GEV shape xi, estimated by probability-weighted moments
 *     (Hosking, Wallis & Wood 1985), must be <= TWIG_EVT_XI_MAX. A clearly
 *     positive xi means a Fréchet-type (heavy) tail, where the Gumbel model
 *     UNDER-estimates the risk, so the predictive layer stands down.
 *   - non-degenerate: some variance.
 *
 * Pure C99 + libm; no OS dependencies.
 */
#ifndef TWIG_EVT_H
#define TWIG_EVT_H

#include <stdint.h>

#define TWIG_EVT_XI_MAX 0.2
#define TWIG_EVT_P_FLOOR 1e-300   /* probabilities are reported as >= this, never 0 */

typedef enum {
    TWIG_EVT_OK = 0,
    TWIG_EVT_DEPENDENT = 1,     /* runs test or lag-1 autocorrelation rejects */
    TWIG_EVT_HEAVY_TAIL = 2,    /* xi above TWIG_EVT_XI_MAX                    */
    TWIG_EVT_DEGENERATE = 3     /* zero variance                              */
} twig_evt_status_t;

typedef struct {
    uint32_t n;
    double   mu, beta;            /* Gumbel location / scale, ns            */
    double   p_exceed;            /* P(window max > budget), point estimate */
    double   p_exceed_lo;         /* lower confidence bound (k sigma)       */
    double   pwcet_1e6, pwcet_1e9;/* extrapolated window-max quantiles at 1e-6 / 1e-9: not bounds */
    double   runs_z;              /* runs-test z score                      */
    double   r1;                  /* lag-1 autocorrelation                  */
    double   xi;                  /* GEV shape estimate (PWM)               */
    int      independent;         /* runs test and r1 both pass             */
    int      degenerate;          /* zero variance: p_exceed is 0 or 1      */
    int      status;              /* twig_evt_status_t                      */
} twig_evt_t;

/* x: chronological window maxima (ns), n >= 4. Returns 0, or -1 if n < 4. */
/* k: one-sided confidence multiplier for p_exceed_lo (e.g. 1.0 ~ 84 %). */
int    twig_evt_fit(const double *x, uint32_t n, double budget_ns, double k, twig_evt_t *out);
double twig_evt_quantile(const twig_evt_t *g, double p_exceed);
const char *twig_evt_status_name(int status);

#endif
