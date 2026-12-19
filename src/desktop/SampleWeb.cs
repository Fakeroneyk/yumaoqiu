using System;
using System.Collections.Generic;
using Microsoft.Web.WebView2.Core;

internal sealed partial class StudioWindow
{
    SamplePlayback playback;
    string afterPlayback;

    bool SampleActive()
    {
        return Trusted() && archiveAvailable;
    }

    void PlaybackDone()
    {
        playback = null;
        string action = afterPlayback;
        afterPlayback = null;
        if (action != null && SampleActive() && !refreshQueued && requestDeadline == 0)
            imports.Handle(action);
    }

    void HandleSample(SampleAction action)
    {
        if (imports == null || !SampleActive()) return;
        switch (action.Kind)
        {
            case "library.dismiss":
                var queued = DesktopProtocol.SourceAction(afterPlayback);
                if (queued != null && queued.Operation == "inspect" && queued.Sequence == action.Sequence)
                    imports.DeferDuringPlayback("library.stop:" + DesktopProtocol.Integer(action.Sequence), ref afterPlayback);
                imports.DismissInspection(action.Sequence);
                if (playback != null && playback.Inspection == action.Sequence) playback.Cancel(null);
                return;
            case "library.release":
                if (playback != null && playback.Sequence == action.Sequence) playback.Cancel(null);
                return;
            case "library.frame":
                if (playback != null) playback.Frame(action);
                return;
        }
        if (playback != null && action.Sequence == playback.Sequence) return;
        string fingerprint;
        long stream;
        bool busy = playback != null || refreshQueued || requestDeadline != 0 || imports.Busy;
        if (!imports.TryPlayback(action.Sequence, action.Parent, out fingerprint, out stream, busy))
        {
            view.CoreWebView2.PostWebMessageAsJson(SamplePlayback.Message(action.Sequence, "failed",
                busy ? ",\"hint\":\"busy\"" : ",\"hint\":\"stale\""));
            return;
        }
        playback = new SamplePlayback(action, previous, fingerprint, stream, client.Sample,
            () => elapsed.ElapsedMilliseconds, SampleActive,
            json => view.CoreWebView2.PostWebMessageAsJson(json), PlaybackDone, () => Finish("CHANNEL"));
        playback.Start();
    }

    void Forbidden(CoreWebView2WebResourceRequestedEventArgs args)
    {
        args.Response = environment.CreateWebResourceResponse(null, 403, "Forbidden",
            "Cache-Control: no-store\r\nContent-Length: 0");
    }

    // Even a range rejection contains the length. Authenticate before reading headers.
    void ServeSample(CoreWebView2WebResourceRequestedEventArgs args)
    {
        var owner = playback;
        var request = args.Request;
        if (owner == null || !SampleResource.Authorized(request.Method, request.Uri, owner.Uri, owner.Available,
            args.RequestedSourceKind == CoreWebView2WebResourceRequestSourceKinds.Document,
            args.ResourceContext == CoreWebView2WebResourceContext.Media))
        {
            Forbidden(args);
            return;
        }

        var headers = new List<string>();
        foreach (var field in request.Headers)
        {
            if (!String.Equals(field.Key, "Range", StringComparison.OrdinalIgnoreCase)) continue;
            headers.Add(field.Value);
            if (headers.Count == 2) break;
        }
        if (headers.Count == 0 && request.Headers.Contains("Range")) headers.Add("");
        var pending = args.GetDeferral();
        bool completed = false;
        Action<SampleRange,SampleResource> respond = (range, body) => {
            if (completed)
            {
                if (body != null) body.Revoke();
                return;
            }
            completed = true;
            try
            {
                if (range == null || playback != owner || !owner.Available || request.Uri != owner.Uri)
                {
                    if (body != null) body.Revoke();
                    Forbidden(args);
                    return;
                }
                string text = range.Status == 206 ? "Partial Content" :
                    range.Status == 416 ? "Range Not Satisfiable" : "OK";
                args.Response = environment.CreateWebResourceResponse(body, range.Status, text, range.Headers);
            }
            catch (Exception)
            {
                if (body != null) body.Revoke();
                if (!ended) Finish("WEBVIEW");
            }
            finally
            {
                try { pending.Complete(); }
                catch (Exception) { if (!ended) Finish("WEBVIEW"); }
            }
        };
        // Registration itself can fail after obtaining the WebView deferral.
        // Complete exactly once even if the page went away during authorization.
        try { owner.Request(headers.ToArray(), respond); }
        catch (Exception)
        {
            respond(null, null);
            if (!ended) Finish("WEBVIEW");
        }
    }
}
