# QNX-Twig target build.
#
# Real target (QNX SDP 8.0 toolchain, the only build that counts as QNX evidence):
#   source ~/qnx800/qnxsdp-env.sh
#   make -C target                 # x86_64 (QEMU target)
#   make -C target ARCH=aarch64le  # Raspberry Pi 4/5 and other ARMv8 boards
#   -> target/build/<arch>/{twigd,twigctl,sensorfuse,ecu_thermal,twigload,twigbench,evt_test}
#
# Linux SIMULATION (gcc/clang + target/sim/qnxsim.c; NOT QNX, results are
# labelled linux-sim everywhere):
#   make -C target PLATFORM=linux-sim          # -> target/build/linux-sim/
#   make -C target PLATFORM=linux-sim check    # host unit tests of the C code
#   make -C target PLATFORM=linux-sim SAN=1    # with ASan/UBSan -> target/build/linux-sim-san/

PLATFORM ?= qnx
ARCH     ?= x86_64
WARN      = -Wall -Wextra -Wshadow -Wno-unused-parameter -Wformat=2 -Wstrict-prototypes
CFLAGS   ?= -O2 -g -std=gnu11 $(WARN)
CPPFLAGS  = -Iinclude

ifeq ($(PLATFORM),qnx)
  QCC     ?= qcc
  CC       = $(QCC) -Vgcc_nto$(ARCH)
  AR       = $(QCC) -Vgcc_nto$(ARCH) -A
  CPPFLAGS += -D_QNX_SOURCE
  OUT      = build/$(ARCH)
  SIMOBJ   =
  LDLIBS   =
  ifeq ($(QNX_TARGET),)
    ifneq ($(MAKECMDGOALS),clean)
      $(error QNX SDP 8.0 environment not set: source qnxsdp-env.sh first, or use PLATFORM=linux-sim)
    endif
  endif
else ifeq ($(PLATFORM),linux-sim)
  CC      ?= cc
  AR       = ar rcs
  CPPFLAGS += -Isim/include -D_GNU_SOURCE -DTWIG_LINUX_SIM=1
  CFLAGS  += -Werror -pthread
  # a sanitizer build gets its own directory, so its objects never mix with a normal build's
  OUT      = build/linux-sim$(if $(filter 1,$(SAN)),-san,)
  SIMOBJ   = $(OUT)/qnxsim.o
  LDLIBS   = -pthread -lrt
  ifeq ($(SAN),1)
    CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
    LDFLAGS += -fsanitize=address,undefined
  endif
else
  $(error PLATFORM must be qnx or linux-sim)
endif

BINS = $(OUT)/twigd $(OUT)/twigctl $(OUT)/sensorfuse $(OUT)/ecu_thermal $(OUT)/twigload \
       $(OUT)/twigbench $(OUT)/evt_test

all: $(BINS)

$(OUT):
	mkdir -p $@

$(OUT)/qnxsim.o: sim/qnxsim.c sim/qnxsim.h | $(OUT)
	$(CC) $(CFLAGS) -c -o $@ $<

$(OUT)/libtwig.o: libtwig/twig.c include/twig/twig.h include/twig/trace.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c -o $@ $<

$(OUT)/libtwig.a: $(OUT)/libtwig.o $(SIMOBJ)
	rm -f $@
	$(AR) $@ $^

$(OUT)/twigd: twigd/twigd.c include/twig/trace.h twigd/evt.c twigd/evt.h twigd/sha256.c twigd/sha256.h $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ twigd/twigd.c twigd/evt.c twigd/sha256.c $(OUT)/libtwig.a -lm $(LDLIBS)

$(OUT)/twigctl: twigctl/twigctl.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

$(OUT)/sensorfuse: demo/sensorfuse.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a -lm $(LDLIBS)

$(OUT)/ecu_thermal: demo/ecu_thermal.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a -lm $(LDLIBS)

$(OUT)/twigload: demo/twigload.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

$(OUT)/twigbench: bench/twigbench.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

# Golden-vector test of the EVT module (portable C; run on the QNX target or host).
$(OUT)/evt_test: tests/evt_test.c tests/evt_vectors.inc twigd/evt.c twigd/evt.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ tests/evt_test.c twigd/evt.c -lm

# Host unit tests of portable C (EVT, SHA-256, histogram, schema checks).
$(OUT)/unit_test: tests/unit_test.c include/twig/trace.h twigd/evt.c twigd/sha256.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ tests/unit_test.c twigd/evt.c twigd/sha256.c $(OUT)/libtwig.a -lm $(LDLIBS)

ifeq ($(PLATFORM),linux-sim)
check: $(OUT)/evt_test $(OUT)/unit_test
	$(OUT)/evt_test
	$(OUT)/unit_test
else
check: $(OUT)/evt_test
	@echo "copy $(OUT)/evt_test to the QNX target and run it; it exits 0 on success"
endif
test: check

clean:
	rm -rf build

.PHONY: all clean check test
