package tw.livingwater.pilot;

import android.app.Activity;
import android.app.AlertDialog;
import android.text.InputFilter;
import android.text.InputType;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.content.Intent;
import android.content.DialogInterface;
import android.view.View;
import android.view.KeyEvent;
import android.widget.TextView;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebResourceRequest;
import android.widget.Toast;

public final class MainActivity extends Activity {
 private AlertDialog prompt;
 private static final String HOME="file:///android_asset/index.html";
 private static final String[] PROJECTS={
  "__PROJECT_ARTHUR__",
  "__PROJECT_JOSEPH__",
  "__PROJECT_MOU__",
  "__PROJECT_LILIAN__"
 };
 @Override public void onCreate(Bundle state){
  super.onCreate(state);
  getWindow().setStatusBarColor(Color.rgb(68,39,60));
  getWindow().setNavigationBarColor(Color.rgb(68,39,60));
  WebView view=new WebView(this);
  view.setBackgroundColor(Color.rgb(255,248,243));
  view.getSettings().setJavaScriptEnabled(false);
  view.getSettings().setAllowFileAccess(false);
  view.getSettings().setAllowContentAccess(false);
  view.setWebViewClient(new WebViewClient(){
   @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req){
    return !req.isForMainFrame()||!req.hasGesture()||open(req.getUrl().toString());
   }
   @Override public boolean shouldOverrideUrlLoading(WebView view,String url){return open(url);}
  });
  setContentView(view);
  view.loadUrl(HOME);
 }
 private boolean open(String url){
  for(int i=0;i<PROJECTS.length;i++)if(PROJECTS[i].equals(url)){ask(i);break;}
  return !HOME.equals(url);
 }
 private int dp(int p){return Math.round(p*getResources().getDisplayMetrics().density);}
 private void ask(final int member){
  if(prompt!=null && prompt.isShowing())return;
  LinearLayout box=new LinearLayout(this);box.setPadding(dp(24),dp(8),dp(24),0);
  EditText code=new EditText(this);
  code.setHint("輸入四位數入口碼");
  code.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD);
  code.setSaveEnabled(false);
  code.setFilters(new InputFilter[]{new InputFilter.LengthFilter(4)});
  if(android.os.Build.VERSION.SDK_INT>=26) code.setImportantForAutofill(EditText.IMPORTANT_FOR_AUTOFILL_NO);
  code.setImeOptions(EditorInfo.IME_ACTION_GO);
  box.addView(code,new LinearLayout.LayoutParams(-1,-2));
  AlertDialog dialog=new AlertDialog.Builder(this)
      .setTitle(LocalGate.NAMES[member]+" 的入口")
      .setMessage("請輸入四位數入口碼，開頭的 0 也要輸入。")
      .setView(box).setNegativeButton("取消",null).setPositiveButton("開啟",null).create();
  prompt=dialog;
  dialog.setOnDismissListener(new DialogInterface.OnDismissListener(){ public void onDismiss(DialogInterface d){code.setText("");if(prompt==dialog)prompt=null;} });
  dialog.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE);
  dialog.show();
  final Runnable check=new Runnable(){ public void run(){
   if(!LocalGate.matches(member,code.getText().toString())){
    code.setText(""); code.setError("入口碼不符"); return;
   }
   dialog.dismiss();
   Intent intent=new Intent(Intent.ACTION_VIEW,Uri.parse(PROJECTS[member]));
   intent.addCategory(Intent.CATEGORY_BROWSABLE);
   try {startActivity(intent);}
   catch(android.content.ActivityNotFoundException ex){
    Toast.makeText(MainActivity.this,"請安裝 ChatGPT 或可開啟網頁的瀏覽器。",Toast.LENGTH_LONG).show();
   }
  }};
  dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(new View.OnClickListener(){ public void onClick(View v){check.run();} });
  code.setOnEditorActionListener(new TextView.OnEditorActionListener(){ public boolean onEditorAction(TextView v,int action,KeyEvent event){if(action==EditorInfo.IME_ACTION_GO){check.run();return true;}return false;} });
  code.requestFocus();
 }
 @Override protected void onDestroy(){
  if(prompt!=null)prompt.dismiss();
  super.onDestroy();
 }
}
