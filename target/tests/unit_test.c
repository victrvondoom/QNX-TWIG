/* Host unit tests for portable target C: SHA-256 (ledger), latency histogram,
 * schema validation. Built by `make -C target PLATFORM=linux-sim check`.
 * These test pure logic only; they say nothing about QNX behaviour. */
#include <twig/twig.h>
#include <twig/trace.h>

#include <stdio.h>
#include <string.h>

#include "../twigd/sha256.h"

static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

static void sha(const char *in, size_t n, char out[65])
{
    twig_sha256_t c;
    twig_sha256_init(&c);
    twig_sha256_update(&c, in, n);
    twig_sha256_hex(&c, out);
}

int main(void)
{
    char h[65];
    /* FIPS 180-4 test vectors */
    sha("", 0, h);
    CHECK(!strcmp(h, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"));
    sha("abc", 3, h);
    CHECK(!strcmp(h, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"));
    const char *m = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    sha(m, strlen(m), h);
    CHECK(!strcmp(h, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"));
    /* incremental == one-shot */
    twig_sha256_t c;
    twig_sha256_init(&c);
    for (size_t i = 0; i < strlen(m); i++) twig_sha256_update(&c, m + i, 1);
    char h2[65];
    twig_sha256_hex(&c, h2);
    CHECK(!strcmp(h, h2));

    /* histogram: monotone, upper bound covers the value, overflow bucket */
    unsigned prev = 0;
    for (uint64_t ns = 1; ns < 40000000ull; ns = ns * 9 / 8 + 1) {
        unsigned b = twig_hist_bucket(ns);
        CHECK(b >= prev);
        CHECK(b < TWIG_HIST_BUCKETS);
        CHECK(twig_hist_upper_ns(b) >= ns || b == TWIG_HIST_BUCKETS - 1);
        prev = b;
    }
    CHECK(twig_hist_bucket(0) == 0);
    CHECK(twig_hist_bucket(UINT64_MAX) == TWIG_HIST_BUCKETS - 1);
    uint32_t hist[TWIG_HIST_BUCKETS] = { 0 };
    for (int i = 0; i < 99; i++) hist[twig_hist_bucket(1000)]++;
    hist[twig_hist_bucket(1000000)]++;
    CHECK(twig_hist_quantile_ns(hist, 100, 0.50) >= 1000 && twig_hist_quantile_ns(hist, 100, 0.50) < 2000);
    CHECK(twig_hist_quantile_ns(hist, 100, 0.995) >= 1000000);
    CHECK(twig_hist_quantile_ns(hist, 0, 0.5) == 0);

    /* schema validation */
    twig_decl_t e = { .key = "k", .type = TWIG_ENUM, .nvariants = 3 };
    CHECK(twig_value_valid(&e, 0) && twig_value_valid(&e, 2) && !twig_value_valid(&e, 3) && !twig_value_valid(&e, -1));
    twig_decl_t b = { .key = "b", .type = TWIG_BOOL };
    CHECK(twig_value_valid(&b, 1) && !twig_value_valid(&b, 2));
    twig_decl_t n = { .key = "n", .type = TWIG_INT, .min = -5, .max = 5 };
    CHECK(twig_value_valid(&n, -5) && twig_value_valid(&n, 5) && !twig_value_valid(&n, 6));
    twig_decl_t x = { .key = "x", .type = 99 };
    CHECK(!twig_value_valid(&x, 0));

    /* protocol layout: the reply carries a NUL-terminated ledger head */
    CHECK(sizeof(((twig_reply_cmd_t *)0)->ledger_head) == 65);
    CHECK(TWIG_PROTO == 2u);

    /* kernel-trace marker strings: the exact text host/twig/kev.py parses
     * (host/tests/test_kev.py checks the same strings) */
    char tr[TWIG_TRACE_STR_MAX];
    snprintf(tr, sizeof tr, TWIG_TRACE_FMT_MISS, "ecu_thermal", 12u, 7u, 5u, 6213000ull, 2000000ull, 40);
    CHECK(!strcmp(tr, "twig miss app=ecu_thermal win=12 cyc=7 gen=5 dur_ns=6213000 budget_ns=2000000 prio=40"));
    snprintf(tr, sizeof tr, TWIG_TRACE_FMT_ROLLBACK, "ecu_thermal", "ctl", 1ll, 0ll, "warmup", 12u, 5u, 311ull,
             "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef");
    CHECK(!strcmp(tr, "twig rollback app=ecu_thermal key=ctl from=1 to=0 mode=warmup win=12 gen=5 seq=311 "
                      "h=0123456789abcdef"));
    snprintf(tr, sizeof tr, TWIG_TRACE_FMT_APPLIED, "ecu_thermal", 6u, 21500ull, 316ull, "fedcba9876543210ff");
    CHECK(!strcmp(tr, "twig applied app=ecu_thermal gen=6 latency_us=21500 seq=316 h=fedcba9876543210"));
    CHECK(TWIG_TRACE_MISS != TWIG_TRACE_ROLLBACK && TWIG_TRACE_ROLLBACK != TWIG_TRACE_APPLIED);

    printf("{\"unit_test\":\"%s\",\"fails\":%d}\n", fails ? "FAIL" : "ok", fails);
    return fails != 0;
}
