package tw.shapefuntion.txreplay;

import android.annotation.SuppressLint;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.util.Log;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.graphics.Insets;
import androidx.core.util.Consumer;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import androidx.webkit.WebViewAssetLoader;
import androidx.window.java.layout.WindowInfoTrackerCallbackAdapter;
import androidx.window.layout.WindowInfoTracker;
import androidx.window.layout.WindowLayoutInfo;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import org.json.JSONObject;

/** 整個 App 就是一個全螢幕網頁，內容全部來自 App 內建檔案。這裡負責摺疊狀態、系統列、鍵盤與返回鍵。 */
public class MainActivity extends ComponentActivity {
    private static final String HOST = WebViewAssetLoader.DEFAULT_DOMAIN;
    private static final int MAX_IMPORT = 20 * 1024 * 1024;

    private FrameLayout root;
    private WebView web;
    private boolean ready;
    private boolean keyboard;
    private WindowLayoutInfo layoutInfo;
    private WindowInfoTrackerCallbackAdapter windowInfo;
    private final ActivityResultLauncher<String[]> picker = registerForActivityResult(new ActivityResultContracts.OpenDocument(), this::sendFile);
    private final Consumer<WindowLayoutInfo> onLayoutInfo = info -> {
        layoutInfo = info;
        sendFold();
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        root = new FrameLayout(this);
        setContentView(root);
        createWeb();

        // 畫面延伸到系統列底下，自己留出狀態列、導覽列、鏡頭孔與鍵盤的位置
        ViewCompat.setOnApplyWindowInsetsListener(root, (view, insets) -> {
            Insets bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            keyboard = insets.isVisible(WindowInsetsCompat.Type.ime());
            sendKeyboard();
            return WindowInsetsCompat.CONSUMED;
        });

        windowInfo = new WindowInfoTrackerCallbackAdapter(WindowInfoTracker.getOrCreate(this));
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (!ready) {
                    moveTaskToBack(true);
                    return;
                }
                web.evaluateJavascript("replayLayout.back()", handled -> {
                    if (!"true".equals(handled)) moveTaskToBack(true); // 縮到背景，不結束模擬
                });
            }
        });
    }

    @SuppressLint("SetJavaScriptEnabled") // 只執行 App 內建的程式：沒有網路權限，其他網址也不會在這裡開
    private void createWeb() {
        ready = false;
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.background));
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setTextZoom(100); // 版面自己控制字級，不受系統字型大小影響而擠壞
        web.addJavascriptInterface(new Host(this, new SaveStore(new File(getFilesDir(), "replay"))), "AndroidReplay");
        WebViewAssetLoader assets = new WebViewAssetLoader.Builder().addPathHandler("/", new WebViewAssetLoader.AssetsPathHandler(this)).build();
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return assets.shouldInterceptRequest(request.getUrl());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (HOST.equals(url.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, url)); // 版權連結用瀏覽器開
                } catch (ActivityNotFoundException ignored) {
                    // 沒有瀏覽器就不開
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                ready = true;
                sendFold();
                sendKeyboard();
            }

            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                if (view != web) return true;
                root.removeView(view); // 背景時被系統收回記憶體：重新載入，從最近一次存檔接續
                view.destroy();
                createWeb();
                return true;
            }
        });
        // 摺疊、旋轉、鍵盤都會改變網頁的位置，摺痕座標跟著重算
        web.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if (l != ol || t != ot || r != or || b != ob) sendFold();
        });
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.loadUrl("https://" + HOST + "/index.html");
    }

    private void sendFold() {
        if (!ready) return;
        String fold = Fold.json(layoutInfo, web.getLeft(), web.getTop(), getResources().getDisplayMetrics().density);
        web.evaluateJavascript("replayLayout.fold(" + fold + ")", null);
    }

    private void sendKeyboard() {
        if (ready) web.evaluateJavascript("replayLayout.keyboard(" + keyboard + ")", null);
    }

    void keepAwake(boolean on) {
        if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    void pickFile() {
        try {
            picker.launch(new String[] {"*/*"}); // CSV 在不同 App 存出來的類型不一樣，不限定；內容由網頁檢查
        } catch (ActivityNotFoundException e) {
            fileOpened(null, null, "這支手機沒有可以選檔案的 App");
        }
    }

    /** 選好的檔案（取消是 null）讀進來交給網頁；檔案可能在雲端硬碟，要在背景讀。 */
    private void sendFile(Uri file) {
        if (file == null) {
            fileOpened(null, null, null);
            return;
        }
        new Thread(() -> {
            String name = "明細", data = null, error = null;
            try (InputStream in = getContentResolver().openInputStream(file)) {
                byte[] bytes = in == null ? new byte[0] : in.readNBytes(MAX_IMPORT + 1);
                if (bytes.length > MAX_IMPORT) error = "檔案太大了，請選交易明細的 Excel 或 CSV";
                else data = Base64.encodeToString(bytes, Base64.NO_WRAP);
                name = displayName(file, name);
            } catch (IOException | RuntimeException e) {
                Log.w("TXReplay", "讀檔失敗", e);
                error = "讀不到這個檔案，請先下載到手機再選";
            }
            String title = name, base64 = data, message = error;
            runOnUiThread(() -> fileOpened(title, base64, message));
        }).start();
    }

    private String displayName(Uri file, String fallback) {
        try (Cursor row = getContentResolver().query(file, new String[] {OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (row != null && row.moveToFirst() && row.getString(0) != null) return row.getString(0);
        }
        return fallback;
    }

    private void fileOpened(String name, String base64, String error) {
        if (isDestroyed() || !ready) return;
        web.evaluateJavascript("replayHost.fileOpened(" + quote(name) + "," + quote(base64) + "," + quote(error) + ")", null);
    }

    private static String quote(String text) {
        return text == null ? "null" : JSONObject.quote(text);
    }

    /** 匯出的檔案已經存好，這裡只是方便直接傳到雲端、訊息或用試算表 App 開；不分享按返回就好。 */
    void share(Uri file, String type) {
        if (isFinishing() || isDestroyed()) return;
        Intent send = new Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, file).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        send.setClipData(ClipData.newRawUri(null, file)); // 讀取權限要跟著 ClipData 才會給到選中的 App
        try {
            startActivity(Intent.createChooser(send, null));
        } catch (ActivityNotFoundException ignored) {
            // 沒有可以分享的 App：檔案仍在下載資料夾
        }
    }

    /** 系統列跟著 App 的配色。 */
    void bars(String color, boolean light) {
        root.setBackgroundColor(Color.parseColor(color));
        WindowInsetsControllerCompat controller = WindowCompat.getInsetsController(getWindow(), root);
        controller.setAppearanceLightStatusBars(light);
        controller.setAppearanceLightNavigationBars(light);
    }

    @Override
    protected void onStart() {
        super.onStart();
        windowInfo.addWindowLayoutInfoListener(this, Runnable::run, onLayoutInfo);
        web.onResume();
    }

    @Override
    protected void onStop() {
        super.onStop();
        windowInfo.removeWindowLayoutInfoListener(onLayoutInfo);
        web.onPause(); // 網頁收到 visibilitychange：暫停播放並存檔
    }

    @Override
    protected void onDestroy() {
        root.removeView(web);
        web.destroy();
        super.onDestroy();
    }
}
