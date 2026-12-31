SUMMARY = "Muse Thing production image"
DESCRIPTION = "ext4 read-only rootfs with Weston kiosk and Chromium showing the Muse Thing faceplate served by musethingd."
LICENSE = "MIT"

require musething-image-base.inc

IMAGE_OVERHEAD_FACTOR = "1.0"
IMAGE_ROOTFS_EXTRA_SPACE = "4096"

IMAGE_INSTALL:append = " \
    superbird-weston-init-kiosk \
"
