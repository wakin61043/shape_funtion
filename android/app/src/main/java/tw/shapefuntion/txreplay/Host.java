package tw.shapefuntion.txreplay;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.util.Log;
import android.webkit.JavascriptInterface;
import java.io.IOException;
import java.io.OutputStream;
import org.json.JSONArray;

/** 網頁裡的 window.AndroidReplay（用法見 android/web/bridge.js）。方法在 WebView 的背景執行緒執行。 */
final class Host {
    private final MainActivity activity;
    private final SaveStore saves;

    Host(MainActivity activity, SaveStore saves) {
        this.activity = activity;
        this.saves = saves;
    }

    @JavascriptInterface
    public String read(String name) {
        return saves.read(name);
    }

    @JavascriptInterface
    public boolean write(String name, String json) {
        return saves.write(name, json);
    }

    @JavascriptInterface
    public boolean remove(String name) {
        return saves.remove(name);
    }

    @JavascriptInterface
    public String names() {
        return new JSONArray(saves.names()).toString();
    }

    @JavascriptInterface
    public void keepAwake(boolean on) {
        activity.runOnUiThread(() -> activity.keepAwake(on));
    }

    @JavascriptInterface
    public void bars(String color, boolean light) {
        activity.runOnUiThread(() -> activity.bars(color, light));
    }

    /** 開系統的選檔畫面；選好後 MainActivity 會呼叫網頁的 replayHost.fileOpened()。 */
    @JavascriptInterface
    public void openFile() {
        activity.runOnUiThread(activity::pickFile);
    }

    /** 存到「下載／TXReplay」，不需要儲存權限；同名時系統會自動加編號。存好後開分享選單，可以直接傳出去。 */
    @JavascriptInterface
    public boolean saveFile(String name, String type, String base64) {
        ContentResolver resolver = activity.getContentResolver();
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.DISPLAY_NAME, name);
        values.put(MediaStore.Downloads.MIME_TYPE, type);
        values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/TXReplay");
        Uri uri = null;
        try {
            uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
            if (uri == null) return false;
            try (OutputStream out = resolver.openOutputStream(uri)) {
                if (out == null) return false;
                out.write(Base64.decode(base64, Base64.DEFAULT));
            }
            Uri saved = uri;
            activity.runOnUiThread(() -> activity.share(saved, type));
            return true;
        } catch (IOException | RuntimeException e) {
            Log.w("TXReplay", "匯出失敗", e);
            if (uri != null) resolver.delete(uri, null, null);
            return false;
        }
    }
}
