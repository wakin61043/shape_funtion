# 網頁用名字呼叫的方法不能改名
-keepclassmembers class * {
    @android.webkit.JavascriptInterface <methods>;
}
