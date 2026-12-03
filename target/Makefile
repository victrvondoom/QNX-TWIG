# QNX-Twig target build — QNX SDP 8.0 toolchain only.
#
#   source ~/qnx800/qnxsdp-env.sh
#   make -C target                 # x86_64 (QEMU target)
#   make -C target ARCH=aarch64le  # Raspberry Pi 4/5 and other ARMv8 boards
#
# Output: target/build/<arch>/{twigd,twigctl,sensorfuse,twigbench,libtwig.a}

ARCH     ?= x86_64
QCC      ?= qcc
CC        = $(QCC) -Vgcc_nto$(ARCH)
AR        = $(QCC) -Vgcc_nto$(ARCH) -A
CPPFLAGS  = -Iinclude -D_QNX_SOURCE
CFLAGS   ?= -O2 -g -std=gnu11 -Wall -Wextra -Wshadow -Wno-unused-parameter
OUT       = build/$(ARCH)

ifeq ($(QNX_TARGET),)
$(error QNX SDP 8.0 environment not set: source qnxsdp-env.sh first)
endif

BINS = $(OUT)/twigd $(OUT)/twigctl $(OUT)/sensorfuse $(OUT)/twigbench

all: $(BINS)

$(OUT):
	mkdir -p $@

$(OUT)/libtwig.o: libtwig/twig.c include/twig/twig.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c -o $@ $<

$(OUT)/libtwig.a: $(OUT)/libtwig.o
	rm -f $@
	$(AR) $@ $^

$(OUT)/twigd: twigd/twigd.c twigd/evt.c twigd/evt.h twigd/sha256.c twigd/sha256.h $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ twigd/twigd.c twigd/evt.c twigd/sha256.c $(OUT)/libtwig.a -lm

$(OUT)/twigctl: twigctl/twigctl.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $< $(OUT)/libtwig.a

$(OUT)/sensorfuse: demo/sensorfuse.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $< $(OUT)/libtwig.a -lm

$(OUT)/twigbench: bench/twigbench.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $< $(OUT)/libtwig.a

clean:
	rm -rf build

.PHONY: all clean

# Golden-vector test of the EVT module (run on the QNX target).
$(OUT)/evt_test: tests/evt_test.c tests/evt_vectors.inc twigd/evt.c twigd/evt.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ tests/evt_test.c twigd/evt.c -lm

test: $(OUT)/evt_test
	@echo "copy $(OUT)/evt_test to the target and run it; it exits 0 on success"

.PHONY: test
