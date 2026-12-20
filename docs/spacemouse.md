# 3Dconnexion SpaceMouse navigation

Manifold Design Studio uses the 3Dconnexion SDK 4 Navigation Library on Windows
for six-axis view navigation. Pan, zoom, orbit, and roll change the camera while
the ordinary mouse remains available for selecting and placing cavities.
Navigation does not move machining features or change the saved design.

## Setup

1. Install the current Windows **3DxWare** driver from
   [3Dconnexion](https://3dconnexion.com/us/drivers/), then connect the SpaceMouse
   by USB or its supported receiver. Wake a wireless device and check its battery.
2. Open Manifold Design Studio and activate the main design window.
3. Select **3D mouse…** in the status bar. Leave navigation enabled and use
   **Open 3Dconnexion Settings** to configure the controller.
4. In the driver's settings, check that the application profile is Manifold
   Design Studio. Adjust speed, axis directions, and navigation preferences there.
5. Return to the design window and gently move the controller cap. **Fit** or
   **F** restores a useful view if the model moves off screen.

Navigation is enabled by default and can be disabled in the app's **3D mouse…**
dialog. The driver controls motion sensitivity and direction; those preferences
are not duplicated by a separate raw-axis mapping in the app. Navigation pauses
while the application is inactive or an application dialog is open.

The driver installation supplies the Navigation Library runtime. End users do
not need the developer SDK package. The application does not bundle vendor SDK
headers, samples, driver files, or runtime binaries.

## Scope and troubleshooting

This integration uses the SDK's camera navigation callbacks and application
focus. Device-specific motion processing and supported connections are handled
by 3DxWare. This release does not claim 3Dconnexion certification or a complete
application-command/button catalog.

If navigation is unavailable, verify that 3DxWare is running and that the device
works in the manufacturer's test utility. Restart the application after installing
or updating the driver. A connected receiver or a successful SDK connection does
not establish that a wireless controller is awake and sending motion.

If the wrong profile appears in 3Dconnexion Settings, activate the design window
and reopen the settings. For drift, release the cap and use the driver's
calibration controls. Check driver speed and axis preferences if movement feels
too fast or reversed.

Camera round-trip and SDK connection checks do not establish the feel or physical
direction of every device. Hardware acceptance should exercise all six axes,
release-to-stop, focus changes, and reconnect behavior on the actual controller.

## SDK and attribution

The integration follows the SDK 4 Navigation Library interface, using the
Navigation Library installed by 3DxWare. Developer information and current SDK
packages are available through the
[3Dconnexion Software Developer Program](https://3dconnexion.com/us/software-developer-program/).

The application displays this SDK credit in **3D mouse… / About 3Dconnexion SDK**:

> 3D input device development tools and related technology are provided under license from 3Dconnexion. © 3Dconnexion 1992 - 2021. All rights reserved.

For driver settings help, see the manufacturer's
[3Dconnexion Properties guidance](https://3dconnexion.com/kr/support/faq/the-3dconnexion-properties-windows-doesnt-open/).
