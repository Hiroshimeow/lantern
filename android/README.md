# Lantern WebView (Android)

A full-screen WebView shell for a Lantern server. The server address is chosen in the app and saved on the device; nothing is hardcoded.

- Minimum Android 10 (API 29). No runtime dependencies beyond the platform.
- Plain `http://` is allowed because Lantern is reached over LAN or Tailscale.
- File uploads use the system file picker; downloads go to the public Downloads folder.
- Back returns to the previous page; the menu has "Đổi địa chỉ server" and "Tải lại".

## Build

The APK is built on GitHub: **Actions → Android WebView APK → Run workflow**. Download the `lantern-webview-debug-apk` artifact from the run.

The build is a debug-signed APK, so install it with "allow unknown apps" enabled on the phone.

To build locally with Android Studio, open the `android/` folder. Studio creates the Gradle wrapper on first sync.
