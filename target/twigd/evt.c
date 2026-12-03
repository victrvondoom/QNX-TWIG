#include "evt.h"

#include <math.h>
#include <string.h>

#define EULER_GAMMA 0.57721566490153286
#define EVT_MAX_N   256

const char *twig_evt_status_name(int s)
{
    switch (s) {
    case TWIG_EVT_OK:         return "ok";
    case TWIG_EVT_DEPENDENT:  return "dependent";
    case TWIG_EVT_HEAVY_TAIL: return "heavy_tail";
    case TWIG_EVT_DEGENERATE: return "degenerate";
    default:                  return "?";
    }
}

double twig_evt_quantile(const twig_evt_t *g, double p)
{
    /* Gumbel: F(x) = exp(-exp(-(x-mu)/beta)); x_p = mu - beta*ln(-ln(1-p)) */
    return g->mu - g->beta * log(-log1p(-p));
}

static int cmp_d(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return x < y ? -1 : x > y;
}

/* Insertion sort: n <= EVT_MAX_N, bounded and allocation-free. */
static void sort_d(double *v, uint32_t n)
{
    for (uint32_t i = 1; i < n; i++) {
        double k = v[i];
        uint32_t j = i;
        while (j > 0 && cmp_d(&v[j - 1], &k) > 0) { v[j] = v[j - 1]; j--; }
        v[j] = k;
    }
}

static double exceed(double mean, double sd, double budget)
{
    double beta = sd * sqrt(6.0) / M_PI, mu = mean - EULER_GAMMA * beta;
    return -expm1(-exp(-(budget - mu) / beta));
}

/* Relative standard error of the sample sd for Gumbel data:
 * sqrt((kurtosis - 1) / 4) / sqrt(n), Gumbel kurtosis = 5.4. */
#define SD_SE 1.0488088481701516

int twig_evt_fit(const double *x, uint32_t n, double budget, double k, twig_evt_t *g)
{
    if (n < 4) return -1;
    if (n > EVT_MAX_N) { x += n - EVT_MAX_N; n = EVT_MAX_N; }
    memset(g, 0, sizeof *g);
    g->n = n;

    double mean = 0, m2 = 0, mx = x[0];
    for (uint32_t i = 0; i < n; i++) {              /* Welford */
        double d = x[i] - mean;
        mean += d / (double)(i + 1);
        m2 += d * (x[i] - mean);
        if (x[i] > mx) mx = x[i];
    }
    double var = m2 / (double)(n - 1);

    /* Runs test above/below the median (ties dropped). */
    double s[EVT_MAX_N];
    memcpy(s, x, sizeof(double) * n);
    sort_d(s, n);
    double med = (n & 1u) ? s[n / 2] : 0.5 * (s[n / 2 - 1] + s[n / 2]);
    uint32_t n1 = 0, n2 = 0, runs = 0;
    int prev = 0;
    for (uint32_t i = 0; i < n; i++) {
        int c = x[i] > med ? 1 : x[i] < med ? -1 : 0;
        if (!c) continue;
        if (c > 0) n1++; else n2++;
        if (c != prev) runs++;
        prev = c;
    }
    double nn = (double)(n1 + n2);
    if (n1 && n2 && nn > 1) {
        double e = 2.0 * n1 * n2 / nn + 1.0;
        double v = 2.0 * n1 * n2 * (2.0 * n1 * n2 - nn) / (nn * nn * (nn - 1.0));
        g->runs_z = v > 0 ? ((double)runs - e) / sqrt(v) : 0.0;
    }
    /* Lag-1 autocorrelation: catches smooth drift and slowly varying load
     * that the runs test (signs only) can miss. */
    if (var > 0.0) {
        double num = 0;
        for (uint32_t i = 1; i < n; i++) num += (x[i] - mean) * (x[i - 1] - mean);
        g->r1 = num / (var * (double)(n - 1));
    }
    g->independent = fabs(g->runs_z) < 1.96 && fabs(g->r1) < 2.0 / sqrt((double)n);

    /* GEV shape by probability-weighted moments on the sorted sample s[]. */
    if (var > 0.0 && n >= 3) {
        double b0 = 0, b1 = 0, b2 = 0, nn1 = (double)(n - 1), nn2 = (double)(n - 2);
        for (uint32_t j = 0; j < n; j++) {
            double jj = (double)j;
            b0 += s[j];
            b1 += jj / nn1 * s[j];
            b2 += jj * (jj - 1.0) / (nn1 * nn2) * s[j];
        }
        b0 /= n; b1 /= n; b2 /= n;
        double den = 3.0 * b2 - b0;
        if (den != 0.0) {
            double c = (2.0 * b1 - b0) / den - log(2.0) / log(3.0);
            g->xi = -(7.8590 * c + 2.9554 * c * c);      /* Hosking's k = -xi */
        }
    }

    if (var <= 0.0) {
        g->degenerate = 1;
        g->status = TWIG_EVT_DEGENERATE;
        g->mu = mean;
        g->p_exceed = g->p_exceed_lo = mx > budget ? 1.0 : 0.0;
        g->pwcet_1e6 = g->pwcet_1e9 = mx;
        return 0;
    }
    g->beta = sqrt(6.0 * var) / M_PI;
    g->mu = mean - EULER_GAMMA * g->beta;
    double z = (budget - g->mu) / g->beta;
    g->p_exceed = -expm1(-exp(-z));                 /* 1 - F(budget), precise */
    /* Trip on the pessimistic-for-the-alarm side: lower mean and lower
     * spread by k standard errors each, so noise in a short sample does not
     * fire the guardrail on a safe variant. */
    double sd = sqrt(var), rel = 1.0 - k * SD_SE / sqrt((double)n);
    g->p_exceed_lo = exceed(mean - k * sd / sqrt((double)n), sd * (rel > 0.05 ? rel : 0.05), budget);
    if (g->p_exceed < TWIG_EVT_P_FLOOR) g->p_exceed = TWIG_EVT_P_FLOOR;
    if (g->p_exceed_lo < TWIG_EVT_P_FLOOR) g->p_exceed_lo = TWIG_EVT_P_FLOOR;
    g->pwcet_1e6 = twig_evt_quantile(g, 1e-6);
    g->pwcet_1e9 = twig_evt_quantile(g, 1e-9);
    g->status = !g->independent ? TWIG_EVT_DEPENDENT
              : g->xi > TWIG_EVT_XI_MAX ? TWIG_EVT_HEAVY_TAIL : TWIG_EVT_OK;
    return 0;
}
