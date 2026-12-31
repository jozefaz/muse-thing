SUMMARY = "Muse Thing development image"
DESCRIPTION = "squashfs-lz4 rootfs with the Weston desktop shell, VNC, and dev tools. Iterate from here, then move to the production image."
LICENSE = "MIT"

SUPERBIRD_ROOTFS_TYPE = "squashfs-lz4"

require musething-image-base.inc

IMAGE_FEATURES += "tools-debug post-install-logging"

IMAGE_INSTALL:append = " \
    packagegroup-musething-dev \
"
