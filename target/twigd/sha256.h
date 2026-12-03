/* Minimal SHA-256 (FIPS 180-4) for twigd's hash-chained event ledger. */
#ifndef TWIG_SHA256_H
#define TWIG_SHA256_H
#include <stddef.h>
#include <stdint.h>

typedef struct { uint32_t h[8]; uint64_t len; uint8_t buf[64]; size_t n; } twig_sha256_t;

void twig_sha256_init(twig_sha256_t *c);
void twig_sha256_update(twig_sha256_t *c, const void *data, size_t len);
void twig_sha256_hex(twig_sha256_t *c, char out[65]);   /* finalises */
#endif
