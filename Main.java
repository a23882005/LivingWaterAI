package test.offline.pinned02;
import android.app.Activity;
import android.os.Bundle;
import android.webkit.*;
import java.io.*;
public class Main extends Activity {
 public void onCreate(Bundle state) {
  super.onCreate(state);
  WebView w=new WebView(this);setContentView(w);w.getSettings().setJavaScriptEnabled(true);
  w.getSettings().setAllowFileAccess(false);w.getSettings().setAllowContentAccess(false);
  w.setWebViewClient(new WebViewClient(){
   public WebResourceResponse shouldInterceptRequest(WebView v,WebResourceRequest r){
    String path=r.getUrl().getPath();
    if("https".equals(r.getUrl().getScheme()) && "apk.invalid".equals(r.getUrl().getHost()) && path!=null && path.matches("/[A-Za-z0-9_.-]+")){
     String type=path.endsWith(".wasm")?"application/wasm":path.endsWith(".html")?"text/html":path.endsWith(".js")?"application/javascript":path.endsWith(".json")?"application/json":"application/octet-stream";
     try{return new WebResourceResponse(type,null,getAssets().open(path.substring(1)));}catch(IOException ignored){}
    }
    return new WebResourceResponse("text/plain","UTF-8",404,"Missing",null,new ByteArrayInputStream(new byte[0]));
   }
  });w.loadUrl("https://apk.invalid/index.html");
 }
}
