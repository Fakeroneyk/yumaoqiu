using System;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;

// The page supplies a list-relative or event-page-relative index, never
// a path, recording ID, offset, archive revision or parent event ID.
internal sealed class CameraAction
{
    internal int Sequence, Parent, Index;
    internal string Kind, Token;

    static bool Number(string value, out int result)
    {
        return Int32.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out result) &&
            value == DesktopProtocol.Integer(result);
    }

    internal static CameraAction Parse(string message)
    {
        if (message == null || message.Length > 90 || !message.StartsWith("camera.", StringComparison.Ordinal))
            return null;
        var args = message.Split(':');
        var action = new CameraAction { Kind = args[0].Substring(7), Index = -1 };
        if (args.Length < 3 || !Number(args[1], out action.Sequence) || action.Sequence < 1 ||
            !CameraQuery.Id(args[2])) return null;
        action.Token = args[2];
        if (action.Kind == "close") return args.Length == 3 ? action : null;
        if (args.Length < 4 || !Number(args[3], out action.Parent) || action.Parent < 1 ||
            action.Parent >= action.Sequence) return null;
        switch (action.Kind)
        {
            case "prev": case "next": case "back": case "events": case "sections":
                return args.Length == 4 ? action : null;
            case "open": case "scans": case "stable": case "risks": case "opinions": case "anchors":
                return args.Length == 5 && Number(args[4], out action.Index) &&
                    action.Index < (action.Kind == "open" ? 20 : CameraController.Limit) ? action : null;
            default: return null;
        }
    }
}

internal sealed partial class ImportController
{
    internal bool CameraNew(int seq) { return seq > catalogSequence; }

    internal LibraryRow CameraTarget(int page, int index)
    {
        if (!active() || !listed || Busy || boundPage == null || page != boundSequence || archive == null ||
            !archive.Ok || boundPage.Revision != archive.Revision || index < 0 || index >= boundPage.Rows.Count)
            return null;
        return boundPage.Rows[index];
    }

    internal StatusReply ClaimCamera(int page, int index, int sequence)
    {
        if (CameraTarget(page, index) == null || sequence <= catalogSequence) return null;
        DismissHistory();
        DismissInspection(0);
        catalogSequence = sequence;
        return archive;
    }

    internal bool CameraCurrent(StatusReply status, int sequence)
    {
        return archive == status && sequence == catalogSequence;
    }
}

// All selection and delivery logic lives on the window thread. The browser
// owns the worker and the single connection until the final reply or cancel.
internal sealed class CameraController : IDisposable
{
    internal const int Limit = 4;
    readonly CameraBrowser browser;
    readonly ImportController imports;
    readonly Func<bool> active;
    readonly Action<string> send;
    readonly Action failed;
    string token;
    int binding, rowCount, index, sequence;
    CameraPage visible, parent;
    bool stopping, disposed;

    internal bool Pending { get; private set; }
    internal bool Open { get { return Pending || visible != null; } }

    internal CameraController(CoreClient client, ImportController catalog, Func<bool> active,
                              Action<string> send, Action failed)
    {
        browser = new CameraBrowser(client);
        imports = catalog;
        this.active = active;
        this.send = send;
        this.failed = failed;
        imports.CameraBound = Bind;
    }

    void Bind(int grant, int count)
    {
        if (Open || disposed) throw new InvalidOperationException();
        token = Guid.NewGuid().ToString("N");
        binding = grant;
        rowCount = count;
        send("{\"type\":\"cameraGrant\",\"seq\":" + DesktopProtocol.Integer(grant) +
            ",\"token\":\"" + token + "\"}");
    }

    internal void Dismiss()
    {
        stopping = Pending;
        token = null;
        parent = visible = null;
        browser.Cancel();
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        imports.CameraBound = null;
        Dismiss();
        browser.Dispose();
    }

    // Validate an action against the exact page just delivered. Do not advance
    // the shared high-water mark for rejected or replayed messages.
    internal void Handle(CameraAction action, bool blocked)
    {
        if (disposed || action == null || action.Token != token || !active()) return;
        if (action.Kind == "close")
        {
            if (Open && sequence == action.Sequence) Dismiss();
            return;
        }
        if (Pending || action.Sequence <= sequence) return;
        bool opening = action.Kind == "open";
        if (opening ? visible != null || action.Parent != binding :
            visible == null || action.Parent != sequence) return;
        int selected = opening ? action.Index : index;
        if (opening)
        {
            // The grant remembers the list size even if a late history
            // response invalidated the live page. Valid rows need a reply.
            if (selected < 0 || selected >= rowCount || !imports.CameraNew(action.Sequence)) return;
            // No selection was claimed. Keep the grant usable when another
            // consumer releases the pipe without rebinding the catalog.
            if (blocked || imports.Busy)
            {
                send(CameraNotice.Failed(action.Sequence, "busy"));
                return;
            }
        }
        var target = imports.CameraTarget(binding, selected);
        if (blocked || imports.Busy || target == null)
        {
            Reject(action.Sequence, blocked || imports.Busy ? "busy" : "stale");
            return;
        }

        CameraPage prior = null, root = null;
        long offset = 0;
        long? revision = null;
        string view = action.Kind;
        switch (view)
        {
            case "open": view = "events"; break;
            case "events": case "sections":
                if (visible.Summary == null || visible.Query.Parent.HasValue || visible.Query.View == view)
                    return;
                break;
            case "next": case "prev":
                prior = visible;
                root = parent;
                offset = prior.Query.Offset + (view == "next" ? Limit : -Limit);
                if (offset < 0 || offset >= prior.Total) return;
                view = prior.Query.View;
                revision = prior.Query.Parent;
                break;
            case "back":
                if (parent == null || !visible.Query.Parent.HasValue) return;
                view = "events";
                offset = parent.Query.Offset;
                break;
            default:
                if (visible.Query.View != "events" || action.Index < 0 || action.Index >= visible.Rows.Count) return;
                var row = visible.Rows[action.Index];
                if (view == "anchors" ? row.Kind != "survey" :
                    row.Kind != "scan" || !row.Counts.ContainsKey(view)) return;
                prior = root = visible;
                revision = row.Revision;
                break;
        }
        var status = imports.ClaimCamera(binding, selected, action.Sequence);
        if (status == null) return;
        if (!opening && !browser.IsCurrent(visible, status, target.Fingerprint))
        {
            Reject(action.Sequence, "stale");
            return;
        }
        index = selected;
        sequence = action.Sequence;
        var query = new CameraQuery(status, target.Fingerprint, view, revision, offset, Limit);
        Read(status, query, prior, root, action.Kind == "back" ? parent : null);
    }

    void Reject(int seq, string hint)
    {
        Dismiss();
        if (!disposed && active()) send(CameraNotice.Failed(seq, hint));
    }

    async void Read(StatusReply status, CameraQuery query, CameraPage prior, CameraPage root, CameraPage returning)
    {
        Pending = true;
        stopping = false;
        try
        {
            CameraPage result = null;
            try
            {
                result = await (returning == null ? browser.LoadAsync(query, prior) :
                    browser.ReturnAsync(returning, visible));
            }
            catch (OperationCanceledException) { if (!stopping) throw; }
            if (disposed || !active()) return;
            if (stopping)
            {
                send(CameraNotice.Cancelled(sequence));
                return;
            }
            var target = imports.CameraTarget(binding, index);
            if (target == null || !imports.CameraCurrent(status, sequence) ||
                !browser.IsCurrent(result, status, target.Fingerprint))
            {
                Reject(sequence, "stale");
                return;
            }
            if (result.State == "error")
            {
                Reject(sequence, result.Hint);
                return;
            }
            if (returning != null && CameraNotice.Rows(returning) != CameraNotice.Rows(result))
                throw new InvalidDataException();
            if (visible != null && (visible.Availability != result.Availability ||
                (visible.Summary != null && !visible.Summary.Same(result.Summary))))
                throw new InvalidDataException();
            visible = result;
            parent = root;
            send(CameraNotice.History(sequence, token, result));
        }
        catch (Exception) { if (!disposed) failed(); }
        finally { Pending = false; }
    }
}
