"""Python twin of target/twigd/evt.c (same algorithm, same answers): the
predictive tail-risk early warning. pwcet_1e6/pwcet_1e9 are model
extrapolations, not certified bounds (see docs/STATISTICAL_VALIDATION.md). Used
for host-side analysis, calibration studies and cross-checking the C code."""
from __future__ import annotations

import math
from dataclasses import dataclass

EULER_GAMMA = 0.57721566490153286
XI_MAX = 0.2          # same as TWIG_EVT_XI_MAX in evt.h
P_FLOOR = 1e-300      # TWIG_EVT_P_FLOOR: probabilities are reported as >= this, never 0
STATUS = {0: "ok", 1: "dependent", 2: "heavy_tail", 3: "degenerate"}


@dataclass
class Fit:
    n: int
    mu: float
    beta: float
    p_exceed: float
    pwcet_1e6: float
    pwcet_1e9: float
    runs_z: float
    independent: bool
    degenerate: bool
    p_exceed_lo: float = 0.0     # one-sided lower confidence bound
    r1: float = 0.0              # lag-1 autocorrelation
    xi: float = 0.0              # GEV shape (PWM); > XI_MAX: heavy tail
    status: int = 0              # 0 ok, 1 dependent, 2 heavy_tail, 3 degenerate

    @property
    def model_ok(self) -> bool:
        return self.status == 0

    @property
    def status_name(self) -> str:
        return STATUS[self.status]

    def quantile(self, p: float) -> float:
        return self.mu - self.beta * math.log(-math.log1p(-p))


def _exceed(mean: float, sd: float, budget: float) -> float:
    beta = sd * math.sqrt(6) / math.pi
    mu = mean - EULER_GAMMA * beta
    return -math.expm1(-math.exp(-(budget - mu) / beta))


# Standard error of the sample sd relative to sd for Gumbel data:
# sqrt((kurtosis - 1) / (4n)) with Gumbel kurtosis 5.4  ->  1.0488 / sqrt(n).
SD_SE = math.sqrt(4.4 / 4.0)


def fit(x: list[float], budget: float, k: float = 1.0) -> Fit:
    if len(x) < 4:
        raise ValueError("need at least 4 window maxima")
    x = x[-256:]
    n = len(x)
    mean = sum(x) / n
    var = sum((v - mean) ** 2 for v in x) / (n - 1)
    s = sorted(x)
    med = s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])
    n1 = n2 = runs = 0
    prev = 0
    for v in x:
        c = 1 if v > med else -1 if v < med else 0
        if not c:
            continue
        n1 += c > 0
        n2 += c < 0
        runs += c != prev
        prev = c
    z = 0.0
    nn = n1 + n2
    if n1 and n2 and nn > 1:
        e = 2 * n1 * n2 / nn + 1
        vv = 2 * n1 * n2 * (2 * n1 * n2 - nn) / (nn * nn * (nn - 1))
        z = (runs - e) / math.sqrt(vv) if vv > 0 else 0.0
    r1 = xi = 0.0
    if var > 0:
        r1 = sum((x[i] - mean) * (x[i - 1] - mean) for i in range(1, n)) / (var * (n - 1))
        b0 = sum(s) / n
        b1 = sum(j / (n - 1) * s[j] for j in range(n)) / n
        b2 = sum(j * (j - 1) / ((n - 1) * (n - 2)) * s[j] for j in range(n)) / n
        den = 3 * b2 - b0
        if den != 0:
            c = (2 * b1 - b0) / den - math.log(2) / math.log(3)
            xi = -(7.8590 * c + 2.9554 * c * c)
    independent = abs(z) < 1.96 and abs(r1) < 2 / math.sqrt(n)
    if var <= 0:
        mx = max(x)
        pe = 1.0 if mx > budget else 0.0
        return Fit(n, mean, 0.0, pe, mx, mx, z, independent, True, pe, r1, xi, 3)
    beta = math.sqrt(6 * var) / math.pi
    mu = mean - EULER_GAMMA * beta
    p = -math.expm1(-math.exp(-(budget - mu) / beta))
    sd = math.sqrt(var)
    lo_sd = sd * max(0.05, 1 - k * SD_SE / math.sqrt(n))
    lo_mean = mean - k * sd / math.sqrt(n)
    p = max(p, P_FLOOR)
    status = 1 if not independent else 2 if xi > XI_MAX else 0
    f = Fit(n, mu, beta, p, 0.0, 0.0, z, independent, False, max(P_FLOOR, _exceed(lo_mean, lo_sd, budget)), r1, xi, status)
    f.pwcet_1e6, f.pwcet_1e9 = f.quantile(1e-6), f.quantile(1e-9)
    return f
