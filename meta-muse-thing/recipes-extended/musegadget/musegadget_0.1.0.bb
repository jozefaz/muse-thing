SUMMARY = "Meta Muse Gadget SDK for Linux (Python)"
DESCRIPTION = "Official Muse Home Link pairing, Noise LinkSession, and VoiceCall SDK. \
Muse Thing uses it for the real voice backend and BLE pairing."
HOMEPAGE = "https://github.com/facebookincubator/muse-gadget-sdk"
LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://LICENSE;md5=53736791ca5584415f1eba8e11bbf53f"

SRC_URI = " \
    git://github.com/facebookincubator/muse-gadget-sdk.git;protocol=https;branch=main;destsuffix=muse-gadget-sdk \
    https://components-file.espressif.com/components/pytorch/executorch/1.6.0-dev.20261112/pytorch__executorch-v1.6.0-dev.20261112.zip;name=executorch;unpack=0 \
    https://components-file.espressif.com/components/espressif/esp-nn/1.5.0/espressif__esp-nn-v1.5.0.zip;name=espnn;unpack=0 \
    https://components-file.espressif.com/components/esphome/esp-micro-speech-features/1.2.3/esphome__esp-micro-speech-features-v1.2.3.zip;name=microspeech;unpack=0 \
"
SRCREV = "bbded79c94d50ed3dfe5b0e4bce882c88d849507"
SRC_URI[executorch.sha256sum] = "7885747a7a47fe81b72f52b52884c122439a3304b117d0774dc05af3e03ba312"
SRC_URI[espnn.sha256sum] = "50bdc2b89b54c1fae5d308a5961bb7a261453bbcc4e384ff1c696dea7514e1ce"
SRC_URI[microspeech.sha256sum] = "052a8f32e7a82f49593bfdc067638a8cee6542443726d1a7e5b01b3bd9d67eac"

S = "${UNPACKDIR}/muse-gadget-sdk"

inherit python_setuptools_build_meta

# Build the optional native Hey Muse detector from the pinned SDK tree.  The
# three ESP Component Registry archives above are fetched by BitBake and
# checksum-verified again by the SDK's build script.  The compiler wrappers
# keep the cross toolchain flags while build.sh passes CC/CXX as one path.
DEPENDS += "unzip-native"

do_compile:append() {
    ww_out="${WORKDIR}/wakeword-build"
    cc_wrap="${WORKDIR}/wakeword-cc"
    cxx_wrap="${WORKDIR}/wakeword-cxx"
    cat > "${cc_wrap}" <<EOF
#!/bin/sh
exec ${CC} "\$@"
EOF
    cat > "${cxx_wrap}" <<EOF
#!/bin/sh
exec ${CXX} "\$@"
EOF
    chmod 0755 "${cc_wrap}" "${cxx_wrap}"
    CC="${cc_wrap}" CXX="${cxx_wrap}" STRIP="${STRIP}" \
        bash "${S}/linux/wakeword/build.sh" \
            --offline --deps "${UNPACKDIR}" --out "${ww_out}"
}

do_install:append() {
    install -d ${D}${nonarch_libdir}/musegadget
    install -m 0644 ${WORKDIR}/wakeword-build/libmuse_wakeword.so \
        ${D}${nonarch_libdir}/musegadget/libmuse_wakeword.so
}

FILES:${PN} += "${nonarch_libdir}/musegadget"
# build.sh strips the shared library and Python loads the unversioned name.
INSANE_SKIP:${PN} += "already-stripped dev-so"

# The Python project lives in the linux/ subdirectory of the repository.
# Its build-system requirement (setuptools>=77) is met by the pinned
# python3-setuptools-native 82.0.1. The wheel includes src/musegadget/data/*.
PEP517_SOURCE_PATH = "${S}/linux"

# Pairing needs BlueZ + D-Bus; the voice transport needs cryptography and
# websockets; the rest of the SDK imports pieces of the Python standard library
# that OE splits out of python3-core.
#
# Checked against the pinned yocto-superbird layers (wrynose, Nov 2026):
# python3 3.14.4, setuptools 82.0.1 (SDK needs >= 77), python3-cryptography
# 46.0.5, python3-websockets 16.0 (SDK needs >= 15), python3-dbus 1.4.0,
# python3-pygobject 3.56.1 and bluez5 5.86 are all in openembedded-core at
# those pins, so this layer needs no extra Python recipes.
RDEPENDS:${PN} += " \
    libstdc++ \
    python3-core \
    python3-modules \
    python3-cryptography \
    python3-websockets \
    python3-dbus \
    python3-pygobject \
    bluez5 \
    ca-certificates \
"
