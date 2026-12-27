package tw.shapefuntion.txreplay;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Rect;
import android.net.Uri;
import android.os.Looper;
import android.view.ViewGroup;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.InputStream;
import java.lang.reflect.Proxy;
import java.util.Base64;
import java.util.List;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowActivity;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35)
public class AppTest {
    @Rule public TemporaryFolder tmp = new TemporaryFolder();

    @Test
    public void savesRoundTrip() {
        SaveStore store = new SaveStore(new File(tmp.getRoot(), "replay"));
        assertEquals("", store.read("abc1"));
        assertTrue(store.names().isEmpty());
        assertTrue(store.write("abc1", "{\"名稱\":\"測試\"}"));
        assertTrue(store.write("_prefs", "{}"));
        assertEquals("{\"名稱\":\"測試\"}", store.read("abc1"));
        List<String> names = store.names();
        assertEquals(2, names.size());
        assertTrue(store.remove("abc1"));
        assertEquals("", store.read("abc1"));
    }

    @Test
    public void rejectsPathsOutsideTheFolder() {
        SaveStore store = new SaveStore(tmp.getRoot());
        assertThrows(IllegalArgumentException.class, () -> store.write("../x", "{}"));
        assertThrows(IllegalArgumentException.class, () -> store.read(null));
    }

    @Test
    public void foldIsInCssPixels() {
        // 內螢幕直立，摺痕在中間（1968 寬、density 2.625），網頁左上角在狀態列下方
        assertEquals("{\"half\":true,\"vertical\":true,\"start\":374.9,\"end\":374.9}", Fold.json(new Rect(984, 0, 984, 2184), true, true, 0, 90, 2.625f));
        assertEquals("{\"half\":false,\"vertical\":false,\"start\":340.6,\"end\":340.6}", Fold.json(new Rect(0, 984, 2184, 984), false, false, 0, 90, 2.625f));
        assertEquals("null", Fold.json(null, 0, 0, 2.625f));
    }

    @Test
    public void servesBuiltInFilesOnly() throws Exception {
        ActivityController<MainActivity> app = Robolectric.buildActivity(MainActivity.class).setup();
        ViewGroup content = app.get().findViewById(android.R.id.content);
        WebView web = (WebView) ((ViewGroup) content.getChildAt(0)).getChildAt(0);
        String site = "https://appassets.androidplatform.net";
        for (String file : List.of("/index.html", "/app.css", "/shared/draw.js", "/data/info.json", "/data/minutes.bin")) {
            WebResourceResponse response = web.getWebViewClient().shouldInterceptRequest(web, request(site + file));
            assertNotNull(file, response);
            assertTrue(file, response.getData().read() >= 0);
        }
        assertFalse(web.getWebViewClient().shouldOverrideUrlLoading(web, request(site + "/index.html")));
        assertTrue(web.getWebViewClient().shouldOverrideUrlLoading(web, request("https://www.tradingview.com/")));
    }

    private static WebResourceRequest request(String url) {
        return (WebResourceRequest) Proxy.newProxyInstance(AppTest.class.getClassLoader(), new Class<?>[] {WebResourceRequest.class},
                (proxy, method, args) -> "getUrl".equals(method.getName()) ? Uri.parse(url) : null);
    }

    @Test
    public void startsPausesAndSurvivesFolding() {
        ActivityController<MainActivity> app = Robolectric.buildActivity(MainActivity.class).setup();
        ViewGroup content = app.get().findViewById(android.R.id.content);
        WebView web = (WebView) ((ViewGroup) content.getChildAt(0)).getChildAt(0);
        assertEquals("https://appassets.androidplatform.net/index.html", Shadows.shadowOf(web).getLastLoadedUrl());
        assertNotNull(Shadows.shadowOf(web).getJavascriptInterface("AndroidReplay"));
        app.get().bars("#151a21", false);
        app.get().keepAwake(true);
        app.pause().stop().start().resume();
        assertFalse(app.get().isFinishing());
        app.pause().stop().destroy();
    }

    @Test
    public void exportSavesTheFileThenOffersToShareIt() throws Exception {
        MainActivity app = Robolectric.buildActivity(MainActivity.class).setup().get();
        byte[] bytes = {'P', 'K', 0, (byte) 0xff, 10};
        String type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
        assertTrue(new Host(app, new SaveStore(tmp.getRoot())).saveFile("trades.xlsx", type, Base64.getEncoder().encodeToString(bytes)));

        Shadows.shadowOf(Looper.getMainLooper()).idle();
        Intent chooser = Shadows.shadowOf(app).getNextStartedActivity();
        assertEquals(Intent.ACTION_CHOOSER, chooser.getAction());
        Intent send = chooser.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class);
        assertEquals(type, send.getType());
        assertTrue((send.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION) != 0);
        try (InputStream saved = app.getContentResolver().openInputStream(send.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class))) {
            assertArrayEquals(bytes, saved.readAllBytes()); // 分享的就是剛存好的檔案
        }
    }

    @Test
    public void importHandsTheChosenFileToThePage() throws Exception {
        MainActivity app = Robolectric.buildActivity(MainActivity.class).setup().get();
        ViewGroup content = app.findViewById(android.R.id.content);
        WebView web = (WebView) ((ViewGroup) content.getChildAt(0)).getChildAt(0);
        web.getWebViewClient().onPageFinished(web, "");
        Uri file = Uri.parse("content://files/trades.csv");
        Shadows.shadowOf(app.getContentResolver()).registerInputStream(file, new ByteArrayInputStream(new byte[] {'a', (byte) 0xff, 10}));

        choose(app, new Intent().setData(file));
        for (int i = 0; i < 100 && !script(web).startsWith("replayHost.fileOpened"); i++) {
            Thread.sleep(20); // 在背景讀檔
            Shadows.shadowOf(Looper.getMainLooper()).idle();
        }
        assertEquals("replayHost.fileOpened(\"明細\",\"Yf8K\",null)", script(web));
        choose(app, null); // 沒選就返回
        assertEquals("replayHost.fileOpened(null,null,null)", script(web));
    }

    private static String script(WebView web) {
        return String.valueOf(Shadows.shadowOf(web).getLastEvaluatedJavascript());
    }

    private void choose(MainActivity app, Intent result) {
        new Host(app, new SaveStore(tmp.getRoot())).openFile();
        Shadows.shadowOf(Looper.getMainLooper()).idle();
        ShadowActivity.IntentForResult started = Shadows.shadowOf(app).getNextStartedActivityForResult();
        assertEquals(Intent.ACTION_OPEN_DOCUMENT, started.intent.getAction());
        Shadows.shadowOf(app).receiveResult(started.intent, result == null ? Activity.RESULT_CANCELED : Activity.RESULT_OK, result);
        Shadows.shadowOf(Looper.getMainLooper()).idle();
    }
}
