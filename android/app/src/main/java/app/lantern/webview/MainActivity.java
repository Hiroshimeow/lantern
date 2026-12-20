package app.lantern.webview;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.view.Menu;
import android.view.MenuItem;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.Toast;

/**
 * Full-screen WebView shell for a Lantern server the user points it at.
 * The address is saved on the device; nothing is hardcoded.
 */
public class MainActivity extends Activity {
    private static final String PREFS = "lantern";
    private static final String KEY_URL = "server_url";
    private static final int REQ_FILE = 1;
    private static final int MENU_CHANGE = 1;
    private static final int MENU_RELOAD = 2;

    private WebView web;
    private Uri serverUri;
    private ValueCallback<Uri[]> filePathCallback;
    private boolean errorDialogShowing;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0B0F17"));
        setContentView(web);
        configureWebView();

        String saved = prefs().getString(KEY_URL, "");
        if (saved.isEmpty()) {
            askServerUrl(true);
        } else {
            open(saved);
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private void configureWebView() {
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        CookieManager.getInstance().setAcceptCookie(true);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri target = request.getUrl();
                if (isOwnPage(target)) {
                    return false;
                }
                // Links to other sites open in the browser, not inside the Lantern shell.
                startActivity(new Intent(Intent.ACTION_VIEW, target));
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    showConnectionError(error.getDescription() == null ? "" : error.getDescription().toString());
                }
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), REQ_FILE);
                } catch (Exception e) {
                    filePathCallback.onReceiveValue(null);
                    filePathCallback = null;
                    Toast.makeText(MainActivity.this, "Không mở được trình chọn file", Toast.LENGTH_SHORT).show();
                    return false;
                }
                return true;
            }
        });

        web.setDownloadListener((url, userAgent, contentDisposition, mimeType, contentLength) -> {
            String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
            DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
            request.setMimeType(mimeType);
            request.addRequestHeader("User-Agent", userAgent);
            String cookies = CookieManager.getInstance().getCookie(url);
            if (cookies != null) {
                request.addRequestHeader("Cookie", cookies);
            }
            request.setTitle(name);
            request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            Toast.makeText(this, "Đang tải: " + name, Toast.LENGTH_SHORT).show();
        });
    }

    private void open(String url) {
        serverUri = Uri.parse(url);
        errorDialogShowing = false;
        web.loadUrl(url);
    }

    /** True when the URL is on the configured server; other http(s) sites leave the shell. */
    private boolean isOwnPage(Uri target) {
        if (serverUri == null || target == null || target.getScheme() == null) {
            return false;
        }
        String scheme = target.getScheme();
        if (!scheme.equals("http") && !scheme.equals("https")) {
            // about:, blob:, data: stay inside the WebView.
            return true;
        }
        return scheme.equalsIgnoreCase(serverUri.getScheme())
                && target.getHost() != null
                && target.getHost().equalsIgnoreCase(serverUri.getHost())
                && effectivePort(target) == effectivePort(serverUri);
    }

    private static int effectivePort(Uri uri) {
        if (uri.getPort() != -1) {
            return uri.getPort();
        }
        return "https".equalsIgnoreCase(uri.getScheme()) ? 443 : 80;
    }

    private void askServerUrl(boolean first) {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setHint("http://100.x.x.x:9999");
        input.setText(prefs().getString(KEY_URL, ""));

        new AlertDialog.Builder(this)
                .setTitle("Địa chỉ Lantern server")
                .setMessage("Nhập địa chỉ đầy đủ, ví dụ http://100.x.x.x:9999 (Tailscale hoặc LAN).")
                .setView(input)
                .setCancelable(!first)
                .setPositiveButton("Mở", (dialog, which) -> {
                    String url = input.getText().toString().trim();
                    if (!url.startsWith("http://") && !url.startsWith("https://")) {
                        Toast.makeText(this, "Địa chỉ phải bắt đầu bằng http:// hoặc https://", Toast.LENGTH_LONG).show();
                        askServerUrl(first);
                        return;
                    }
                    prefs().edit().putString(KEY_URL, url).apply();
                    open(url);
                })
                .setNegativeButton(first ? "Thoát" : "Hủy", (dialog, which) -> {
                    if (first) {
                        finish();
                    }
                })
                .show();
    }

    private void showConnectionError(String description) {
        if (errorDialogShowing) {
            return;
        }
        errorDialogShowing = true;
        new AlertDialog.Builder(this)
                .setTitle("Không kết nối được Lantern")
                .setMessage(serverUri + "\n" + description
                        + "\n\nKiểm tra Tailscale/LAN rồi thử lại, hoặc đổi địa chỉ server.")
                .setCancelable(false)
                .setPositiveButton("Thử lại", (dialog, which) -> open(serverUri.toString()))
                .setNeutralButton("Đổi địa chỉ", (dialog, which) -> {
                    errorDialogShowing = false;
                    askServerUrl(false);
                })
                .show();
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, MENU_CHANGE, 0, "Đổi địa chỉ server");
        menu.add(0, MENU_RELOAD, 1, "Tải lại");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        if (item.getItemId() == MENU_CHANGE) {
            askServerUrl(false);
        } else if (item.getItemId() == MENU_RELOAD) {
            web.reload();
        }
        return true;
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE && filePathCallback != null) {
            filePathCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data));
            filePathCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
