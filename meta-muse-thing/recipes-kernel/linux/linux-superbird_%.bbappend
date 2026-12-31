# Enable dual-role USB (DWC2 host mode for a USB DAC) and the USB Audio Class
# driver. The BSP kernel recipe merges every extra *.cfg file in UNPACKDIR.
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI += "file://musething-usb-host.cfg"
