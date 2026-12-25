package tw.shapefuntion.txreplay;

import android.util.AtomicFile;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/** 模擬紀錄與偏好設定：每個名稱一個 JSON 檔，內容由網頁決定。寫到一半當機時保留上一份。 */
final class SaveStore {
    private static final Pattern NAME = Pattern.compile("_prefs|[a-z0-9][a-z0-9-]{0,39}");
    private static final String EXT = ".json";
    private final File dir;

    SaveStore(File dir) {
        this.dir = dir;
    }

    private AtomicFile file(String name) {
        if (name == null || !NAME.matcher(name).matches()) throw new IllegalArgumentException("代號不正確");
        return new AtomicFile(new File(dir, name + EXT));
    }

    /** 沒有這個檔案時回傳空字串。 */
    synchronized String read(String name) {
        try {
            return new String(file(name).readFully(), StandardCharsets.UTF_8);
        } catch (IOException e) {
            return "";
        }
    }

    synchronized boolean write(String name, String json) {
        AtomicFile file = file(name);
        if (!dir.isDirectory() && !dir.mkdirs()) return false;
        FileOutputStream out = null;
        try {
            out = file.startWrite();
            out.write(json.getBytes(StandardCharsets.UTF_8));
            file.finishWrite(out);
            return true;
        } catch (IOException e) {
            if (out != null) file.failWrite(out);
            return false;
        }
    }

    synchronized boolean remove(String name) {
        AtomicFile file = file(name);
        file.delete();
        return !file.getBaseFile().exists();
    }

    synchronized List<String> names() {
        List<String> out = new ArrayList<>();
        String[] files = dir.list();
        if (files == null) return out;
        for (String f : files) {
            if (f.endsWith(EXT)) out.add(f.substring(0, f.length() - EXT.length()));
        }
        return out;
    }
}
