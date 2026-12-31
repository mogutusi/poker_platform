package com.wails.app;

import android.net.Uri;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.ByteArrayInputStream;
import java.util.HashMap;
import java.util.Map;

/** Only static local GETs. Wails runtime calls use the built-in JNI bridge. */
class LocalContent extends WebViewClient {
    private final WailsBridge assets;

    LocalContent(WailsBridge bridge) {
        this.assets = bridge;
    }

    private static boolean local(Uri uri) {
        return "https".equals(uri.getScheme()) && "wails.localhost".equals(uri.getEncodedAuthority());
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, String url) {
        return !local(Uri.parse(url));
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        return !local(request.getUrl());
    }

    @Override
    public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        Uri uri = request.getUrl();
        if (!local(uri) || !"GET".equals(request.getMethod())) {
            return response("text/plain", 403, new byte[0]);
        }

        // The stock PathHandler drops both the RSC header and the query string.
        boolean rsc = false;
        for (Map.Entry<String, String> h : request.getRequestHeaders().entrySet()) {
            if ("RSC".equalsIgnoreCase(h.getKey()) && "1".equals(h.getValue())) rsc = true;
        }
        String path = uri.getEncodedPath();
        if (path == null || path.isEmpty()) path = "/";
        String query = rsc ? "_poker_rsc=1" : uri.getEncodedQuery();
        String target = query == null ? path : path + "?" + query;
        byte[] data = assets.serveAsset(target, "GET", "{}");
        if (data == null) return response("text/plain", 404, new byte[0]);

        // JNI returns only the body, so restore MIME separately from the URL.
        String source = path.equals("/_next/image") ? uri.getQueryParameter("url") : path;
        if (source == null) return response("text/plain", 404, new byte[0]);
        String mime = assets.getAssetMimeType(source);
        if (rsc) mime = "text/x-component";
        else if (path.endsWith(".js")) mime = "text/javascript";
        else if (source.endsWith(".avif")) mime = "image/avif";
        else if (!source.contains(".")) mime = "text/html";
        return response(mime, 200, data);
    }

    private static WebResourceResponse response(String mime, int status, byte[] data) {
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-store");
        headers.put("X-Content-Type-Options", "nosniff");
        String script = mime.equals("text/javascript") ? "'self' 'wasm-unsafe-eval'" : "'self' 'unsafe-inline'";
        headers.put("Content-Security-Policy", "default-src 'self'; script-src " + script + "; "
                + "style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; "
                + "connect-src 'self'; worker-src 'self'; object-src 'none'; frame-src 'none'; "
                + "frame-ancestors 'none'; base-uri 'none'; form-action 'none'");
        return new WebResourceResponse(mime, mime.startsWith("text/") ? "UTF-8" : null, status,
                status == 200 ? "OK" : "Blocked", headers, new ByteArrayInputStream(data));
    }
}
