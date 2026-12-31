SUMMARY = "Meta Muse Gadget SDK for Linux (Python)"
DESCRIPTION = "Official Muse Home Link pairing, Noise LinkSession, and VoiceCall SDK. \
Muse Thing uses it for the real voice backend and BLE pairing."
HOMEPAGE = "https://github.com/facebookincubator/muse-gadget-sdk"
LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://LICENSE;md5=53736791ca5584415f1eba8e11bbf53f"

SRC_URI = "git://github.com/facebookincubator/muse-gadget-sdk.git;protocol=https;branch=main;destsuffix=muse-gadget-sdk"
SRCREV = "bbded79c94d50ed3dfe5b0e4bce882c88d849507"

S = "${UNPACKDIR}/muse-gadget-sdk"

inherit python_setuptools_build_meta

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
    python3-core \
    python3-modules \
    python3-cryptography \
    python3-websockets \
    python3-dbus \
    python3-pygobject \
    bluez5 \
    ca-certificates \
"
