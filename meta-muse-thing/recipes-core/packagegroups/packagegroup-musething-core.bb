SUMMARY = "Muse Thing core runtime"
DESCRIPTION = "BSP runtime + graphics + Chromium kiosk + the Muse Thing daemon + the Muse SDK. Weston kiosk vs desktop is picked at the image level."
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

inherit packagegroup

PACKAGES = "${PN}"

# USB Ethernet adapters for host mode (USB DAC + wired internet on a hub).
# The modules come from the BSP's superbird-usb-host.cfg.
USB_HOST_NET_MODULES = " \
    kernel-module-usbnet \
    kernel-module-cdc-ether \
    kernel-module-cdc-ncm \
    kernel-module-rndis-host \
    kernel-module-r8152 \
    kernel-module-ax88179-178a \
"

# BlueALSA (A2DP source) exposes a paired Bluetooth speaker as an ALSA PCM.
RDEPENDS:${PN} = " \
    packagegroup-superbird-runtime \
    \
    musething \
    musegadget \
    bluealsa \
    ${USB_HOST_NET_MODULES} \
    \
    mesa \
    weston \
    blank-cursor \
    cursor-suppress \
    superbird-fbpaint \
    \
    chromium-ozone-wayland \
    chromium-kiosk \
"
