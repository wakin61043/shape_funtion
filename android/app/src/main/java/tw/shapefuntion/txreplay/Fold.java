package tw.shapefuntion.txreplay;

import android.graphics.Rect;
import androidx.window.layout.DisplayFeature;
import androidx.window.layout.FoldingFeature;
import androidx.window.layout.WindowLayoutInfo;
import java.util.Locale;

/** 把系統給的摺痕位置換成網頁看得懂的 JSON（單位是 CSS px，以網頁左上角為原點）。 */
final class Fold {
    private Fold() {}

    /** left、top：網頁在視窗裡的位置；density：1 CSS px 是幾個實體像素。沒有摺痕時回傳 "null"。 */
    static String json(WindowLayoutInfo info, int left, int top, float density) {
        if (info != null) {
            for (DisplayFeature feature : info.getDisplayFeatures()) {
                if (feature instanceof FoldingFeature) {
                    FoldingFeature fold = (FoldingFeature) feature;
                    boolean vertical = fold.getOrientation() == FoldingFeature.Orientation.VERTICAL;
                    return json(fold.getBounds(), vertical, fold.getState() == FoldingFeature.State.HALF_OPENED, left, top, density);
                }
            }
        }
        return "null";
    }

    static String json(Rect bounds, boolean vertical, boolean half, int left, int top, float density) {
        float start = ((vertical ? bounds.left - left : bounds.top - top)) / density;
        float end = ((vertical ? bounds.right - left : bounds.bottom - top)) / density;
        return String.format(Locale.ROOT, "{\"half\":%b,\"vertical\":%b,\"start\":%.1f,\"end\":%.1f}", half, vertical, start, end);
    }
}
