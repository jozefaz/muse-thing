SUMMARY = "Muse Thing daemon, faceplate, and hardware controls"
DESCRIPTION = "Python voice daemon and local web faceplate for Spotify Car Thing \
(Superbird). Captures the 4-mic PDM array, runs the official Muse Gadget SDK voice \
call, renders an 800x480 kiosk UI, and grabs the front-panel buttons, rotary wheel, \
and mute key."
HOMEPAGE = "https://github.com/facebookincubator/muse-gadget-sdk"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

# Build from this repository working tree (three levels above the recipe).
inherit externalsrc systemd

EXTERNALSRC = "${THISDIR}/../../.."
EXTERNALSRC_BUILD = "${WORKDIR}/build"
SRC_URI = ""

PV = "0.1.0"

# Written by the release workflow before a CI build. Local builds use a small
# marker file instead of a stale CI identity.
MUSETHING_BUILD_INFO ?= "${EXTERNALSRC}/build-release-info.json"

SYSTEMD_SERVICE:${PN} = "musethingd.service musething-import-token.service"
SYSTEMD_AUTO_ENABLE = "enable"

# alsa-utils-aplay ships both aplay and arecord in the pinned oe-core recipe.
RDEPENDS:${PN} += " \
    python3-core \
    python3-modules \
    alsa-utils-aplay \
    musegadget \
    bluez5 \
    bluealsa \
    python3-dbus \
    python3-pygobject \
"

do_compile[noexec] = "1"

do_install() {
    install -d ${D}${nonarch_libdir}/musething/musething
    install -m 0644 ${EXTERNALSRC}/musething/*.py \
        ${D}${nonarch_libdir}/musething/musething/

    install -d ${D}${datadir}/musething/web
    for asset in index.html style.css app.js favicon.svg; do
        install -m 0644 ${EXTERNALSRC}/web/$asset ${D}${datadir}/musething/web/$asset
    done

    install -d ${D}${bindir}
    install -m 0755 ${THISDIR}/files/musethingd ${D}${bindir}/musethingd
    install -m 0755 ${THISDIR}/files/musething-setup ${D}${bindir}/musething-setup
    install -m 0755 ${THISDIR}/files/musething-doctor ${D}${bindir}/musething-doctor
    install -m 0755 ${THISDIR}/files/musething-wait ${D}${bindir}/musething-wait

    install -d ${D}${systemd_system_unitdir}
    install -m 0644 ${THISDIR}/files/musethingd.service \
        ${D}${systemd_system_unitdir}/musethingd.service
    install -m 0644 ${THISDIR}/files/musething-import-token.service \
        ${D}${systemd_system_unitdir}/musething-import-token.service

    # Hold the Chromium kiosk until the daemon answers on loopback.
    install -d ${D}${systemd_system_unitdir}/chromium-kiosk.service.d
    install -m 0644 ${THISDIR}/files/chromium-kiosk-musething.conf \
        ${D}${systemd_system_unitdir}/chromium-kiosk.service.d/10-musething.conf

    # DHCP on USB Ethernet adapters for host mode (USB DAC + network).
    install -d ${D}${sysconfdir}/systemd/network
    install -m 0644 ${THISDIR}/files/20-musething-usb-ethernet.network \
        ${D}${sysconfdir}/systemd/network/20-musething-usb-ethernet.network

    install -d ${D}${sysconfdir}
    if [ -f "${MUSETHING_BUILD_INFO}" ]; then
        install -m 0644 "${MUSETHING_BUILD_INFO}" ${D}${sysconfdir}/musething-build.json
    else
        printf '%s\n' '{"schema":1,"source":"local"}' > ${D}${sysconfdir}/musething-build.json
        chmod 0644 ${D}${sysconfdir}/musething-build.json
    fi
}

FILES:${PN} = " \
    ${nonarch_libdir}/musething/musething \
    ${datadir}/musething/web \
    ${bindir}/musethingd \
    ${bindir}/musething-setup \
    ${bindir}/musething-doctor \
    ${bindir}/musething-wait \
    ${systemd_system_unitdir}/musethingd.service \
    ${systemd_system_unitdir}/musething-import-token.service \
    ${systemd_system_unitdir}/chromium-kiosk.service.d/10-musething.conf \
    ${sysconfdir}/systemd/network/20-musething-usb-ethernet.network \
    ${sysconfdir}/musething-build.json \
"
