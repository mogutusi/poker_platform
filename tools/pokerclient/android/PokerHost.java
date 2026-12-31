package com.wails.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.os.Looper;
import android.provider.Settings;
import android.text.Editable;
import android.text.InputType;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.webkit.WebView;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.Toast;
import androidx.activity.OnBackPressedCallback;
import androidx.core.content.FileProvider;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;

/** Private JNI endpoint. Never register this class with addJavascriptInterface. */
final class PokerHost {
    private static volatile PokerHost current;
    private static native void register();
    private static native boolean blocksBack();
    private final Activity activity;
    private final Runnable loadPage;
    private AlertDialog dialog;
    private boolean loading;

    PokerHost(MainActivity activity, Runnable loadPage) {
        this.activity = activity;
        this.loadPage = loadPage;
        current = this;
        register();
        // Cover both the hardware button and predictive Back on recent Android.
        activity.getOnBackPressedDispatcher().addCallback(activity, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() {
                if (!active() || blocksBack()) return;
                WebView view = activity.findViewById(R.id.webview);
                if (view.canGoBack()) view.goBack();
                else activity.moveTaskToBack(true);
            }
        });
        if (Build.VERSION.SDK_INT >= 35) {
            // Edge-to-edge is mandatory. Keep page controls inside cutouts and
            // system bars, and keep login inputs above the software keyboard.
            View root = activity.findViewById(R.id.main_container);
            ViewCompat.setOnApplyWindowInsetsListener(root, (view, insets) -> {
                Insets safe = insets.getInsets(WindowInsetsCompat.Type.systemBars()
                        | WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsetsCompat.CONSUMED;
            });
        }
    }

    static void detach(Activity activity) {
        PokerHost host = current;
        if (host == null || host.activity != activity) return;
        current = null;
        if (host.dialog != null) host.dialog.dismiss();
    }

    private static byte[] bytes(String text) {
        return text.getBytes(StandardCharsets.UTF_8);
    }

    private boolean active() {
        return current == this && !activity.isFinishing() && !activity.isDestroyed();
    }

    // Go starts main on a worker. Never block the Android UI thread on a Go
    // operation: prompt waits below are on the caller's background thread.
    private static byte[] dispatch(String op, String arg) throws Exception {
        PokerHost host = current;
        if (host == null || Looper.myLooper() == Looper.getMainLooper()) return null;
        switch (op) {
            case "home": return bytes(host.activity.getFilesDir().getAbsolutePath());
            case "package": return bytes(host.activity.getApplicationInfo().sourceDir);
            case "open":
                host.activity.runOnUiThread(() -> {
                    if (host.active() && !host.loading) {
                        host.loading = true;
                        host.loadPage.run();
                    }
                });
                return bytes("");
            case "first": case "firstRetry": case "rebind": case "rebindRetry":
            case "error": return host.prompt(op);
            case "install": return host.install(arg);
            default: return null;
        }
    }

    private <T> T onUI(Callable<T> work) throws Exception {
        FutureTask<T> task = new FutureTask<>(work);
        activity.runOnUiThread(task);
        return task.get();
    }

    private byte[] prompt(String op) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        byte[][] result = {new byte[0]};
        onUI(() -> {
            if (!active()) {
                done.countDown();
                return null;
            }
            if (op.equals("error")) {
                dialog = new AlertDialog.Builder(activity).setTitle("启动失败")
                        .setMessage("无法载入安全配置或本机资源，请关闭后重试，或联系管理员。")
                        .setPositiveButton("关闭", null).create();
                dialog.setOnDismissListener(d -> {
                    if (active()) activity.finish();
                    done.countDown();
                });
                dialog.show();
                return null;
            }
            LinearLayout box = new LinearLayout(activity);
            box.setOrientation(LinearLayout.VERTICAL);
            int margin = (int)(24 * activity.getResources().getDisplayMetrics().density);
            box.setPadding(margin, margin / 2, margin, 0);
            if (Build.VERSION.SDK_INT >= 26) {
                box.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
            }
            if (Build.VERSION.SDK_INT >= 29) {
                box.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
            }
            EditText name = new EditText(activity);
            name.setHint("账号");
            name.setSingleLine();
            name.setSaveEnabled(false);
            box.addView(name);
            EditText secret = new EditText(activity);
            secret.setHint("32 位 K_user（输入可见）");
            secret.setSingleLine();
            secret.setSaveEnabled(false);
            secret.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
            secret.setImeOptions(EditorInfo.IME_ACTION_DONE | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
            box.addView(secret);

            boolean firstBinding = op.startsWith("first");
            dialog = new AlertDialog.Builder(activity)
                    .setTitle(firstBinding ? "绑定本机账号" : "更换账号或密钥")
                    .setMessage("请填写管理员私发的密钥。密钥可见，请避免旁人查看。登录成功后才会加密保存。")
                    .setView(box).setPositiveButton("继续", null).setNegativeButton("取消", null).create();
            dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
            dialog.setCanceledOnTouchOutside(false);
            dialog.setOnDismissListener(d -> {
                secret.getText().clear();
                dialog = null;
                // Finish only the Activity that showed this dialog, never a
                // replacement Activity that is already starting up.
                if (firstBinding && result[0].length == 0 && active()) activity.finish();
                done.countDown();
            });
            dialog.show();
            if (op.endsWith("Retry")) name.setError("请检查账号和密钥");
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
                String account = name.getText().toString().trim();
                if (account.isEmpty() || account.codePointCount(0, account.length()) > 15) {
                    name.setError("请输入 1 至 15 个字符的账号");
                    return;
                }
                Editable key = secret.getText();
                int first = 0, last = key.length();
                while (first < last && Character.isWhitespace(key.charAt(first))) first++;
                while (last > first && Character.isWhitespace(key.charAt(last - 1))) last--;
                if (last - first != 32) {
                    secret.setError("密钥必须为 32 位十六进制字符");
                    return;
                }
                for (int i = first; i < last; i++) {
                    char ch = key.charAt(i);
                    if (ch > 127 || Character.digit(ch, 16) < 0) {
                        secret.setError("密钥只能包含数字和 A 至 F");
                        return;
                    }
                }
                byte[] user = bytes(account);
                byte[] binding = new byte[32 + user.length];
                System.arraycopy(user, 0, binding, 32, user.length);
                for (int i = 0; i < 32; i++) binding[i] = (byte) key.charAt(first + i);
                result[0] = binding;
                dialog.dismiss();
            });
            return null;
        });
        done.await();
        return result[0];
    }

    @SuppressWarnings("deprecation")
    private static Signature[] signers(PackageInfo info) {
        if (Build.VERSION.SDK_INT < 28) return info.signatures;
        return info.signingInfo == null ? null : info.signingInfo.getApkContentsSigners();
    }

    @SuppressWarnings("deprecation")
    private byte[] install(String path) throws Exception {
        // Only the APK selected and authenticated in Go reaches this method.
        // Copy into a dedicated FileProvider directory: never share vault files.
        File source = new File(path).getCanonicalFile();
        if (!source.isFile() || !source.getPath().startsWith(activity.getFilesDir().getCanonicalPath() + "/"))
            return null;
        File directory = new File(activity.getCacheDir(), "updates");
        if (!directory.isDirectory() && !directory.mkdirs()) return null;
        File staged = new File(directory, "next.apk");
        try (FileInputStream in = new FileInputStream(source);
             FileOutputStream out = new FileOutputStream(staged)) {
            byte[] buffer = new byte[65536];
            int count;
            while ((count = in.read(buffer)) != -1) out.write(buffer, 0, count);
        }
        PackageManager pm = activity.getPackageManager();
        int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo old = pm.getPackageInfo(activity.getPackageName(), flags);
        PackageInfo next = pm.getPackageArchiveInfo(staged.getAbsolutePath(), flags);
        if (next == null || !old.packageName.equals(next.packageName) || next.versionCode <= old.versionCode
                || signers(old) == null || signers(old).length != 1 || !Arrays.equals(signers(old), signers(next))) {
            staged.delete();
            return null;
        }
        return onUI(() -> {
            if (!active()) return null;
            if (Build.VERSION.SDK_INT >= 26 && !pm.canRequestPackageInstalls()) {
                Toast.makeText(activity, "请允许安装本应用的更新，再返回游戏点确认安装。", Toast.LENGTH_LONG).show();
                activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + activity.getPackageName())));
                return bytes("permission");
            }
            Uri uri = FileProvider.getUriForFile(activity, activity.getPackageName() + ".fileprovider", staged);
            activity.startActivity(new Intent(Intent.ACTION_VIEW)
                    .setDataAndType(uri, "application/vnd.android.package-archive")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
            return bytes("started");
        });
    }
}
