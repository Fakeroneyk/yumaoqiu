using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

internal sealed partial class CoreClient
{
    // Reserve the shared connection for the whole operation, including cancellation.
    internal async Task<CameraPage> CameraAsync(CameraQuery query, CancellationToken cancel)
    {
        if (query == null) throw new ArgumentNullException("query");
        cancel.ThrowIfCancellationRequested();
        if (Interlocked.CompareExchange(ref busy, 1, 0) != 0) throw new InvalidOperationException();
        try
        {
            var result = await Task.Run(() => CameraLoop(query, cancel)).ConfigureAwait(false);
            cancel.ThrowIfCancellationRequested();
            if (!IsRunning) throw new IOException();
            return result;
        }
        finally { Interlocked.Exchange(ref busy, 0); }
    }

    CameraPage CameraLoop(CameraQuery query, CancellationToken cancel)
    {
        string operation = Guid.NewGuid().ToString("N");
        string id = operation, command = "camera.history";
        bool cancelling = false;
        int finished = 0;
        // A stuck pipe cannot be handed to the next request. Allow the service's
        // cooperative 120 s timeout to finish before closing the Windows job.
        using (var watchdog = new Timer(delegate
        {
            if (Interlocked.Exchange(ref finished, 1) == 0) Dispose();
        }, null, 130000, Timeout.Infinite))
        {
            try
            {
                cancel.ThrowIfCancellationRequested();
                for (;;)
                {
                    byte[] request = DesktopProtocol.CameraRequest(query, operation, id, command);
                    var page = ExchangeOwned(request, stream => DesktopProtocol.ReadCamera(stream, query, operation, id));
                    if (page.State != "running")
                    {
                        if (Interlocked.Exchange(ref finished, 1) != 0) throw new TimeoutException();
                        cancel.ThrowIfCancellationRequested();
                        if (page.State == "cancelled") throw new InvalidDataException();
                        return page;
                    }
                    id = Guid.NewGuid().ToString("N");
                    if (!cancelling && cancel.WaitHandle.WaitOne(25))
                    {
                        cancelling = true;
                        command = "library.cancel";
                    }
                    else
                    {
                        if (cancelling) Thread.Sleep(10);
                        command = "library.progress";
                    }
                }
            }
            catch (OperationCanceledException) { throw; }
            catch
            {
                Dispose();
                throw;
            }
            finally { Interlocked.Exchange(ref finished, 1); }
        }
    }
}

// One owner per view. Switching selection invalidates the old answer immediately
// but the next operation waits for its predecessor to drain the single pipe.
internal sealed class CameraBrowser : IDisposable
{
    readonly object gate = new object(), owner = new object();
    CameraPage visible;
    readonly CoreClient client;
    CancellationTokenSource active;
    Task previous = Task.FromResult(0);
    bool closed;

    internal CameraBrowser(CoreClient owner)
    {
        if (owner == null) throw new ArgumentNullException("owner");
        client = owner;
    }

    internal Task<CameraPage> LoadAsync(CameraQuery query, CameraPage prior = null)
    {
        return Start(query, prior, null);
    }

    // Re-read a noninitial event page only through its still-visible child.
    // The window also compares the entire original row set before delivery.
    internal Task<CameraPage> ReturnAsync(CameraPage parent, CameraPage child)
    {
        if (parent == null || child == null) throw new InvalidDataException();
        return Start(parent.Query, parent, child);
    }

    Task<CameraPage> Start(CameraQuery query, CameraPage prior, CameraPage child)
    {
        if (query == null) throw new ArgumentNullException("query");
        lock (gate)
        {
            if (closed) throw new ObjectDisposedException("CameraBrowser");
            if (prior != null && (prior.Owner != owner || !query.SameSource(prior.Query)))
                throw new InvalidDataException();
            if (child != null && (child != visible || !child.Query.Parent.HasValue ||
                child.State != "history" || prior.State != "history" || query.View != "events" ||
                !query.SameSource(child.Query) || !child.Summary.Same(prior.Summary) ||
                !prior.Rows.Exists(row => row.Revision == child.Query.Parent)))
                throw new InvalidDataException();
            visible = null;
            if (active != null) active.Cancel();
            var stop = active = new CancellationTokenSource();
            Task wait = previous;
            var next = Task.Run(async delegate
            {
                try
                {
                    try { await wait.ConfigureAwait(false); }
                    catch (OperationCanceledException) { }
                    catch (Exception) { if (!client.IsRunning) throw new IOException(); }
                    stop.Token.ThrowIfCancellationRequested();
                    var page = await client.CameraAsync(query, stop.Token).ConfigureAwait(false);
                    if (page.State == "history")
                    {
                        if (child != null)
                        {
                            if (page.Total != prior.Total || !prior.Summary.Same(page.Summary))
                                throw new InvalidDataException();
                        }
                        else if (prior != null) page.CheckRelated(prior);
                        else if (query.Parent.HasValue || query.Offset != 0) throw new InvalidDataException();
                    }
                    lock (gate)
                    {
                        stop.Token.ThrowIfCancellationRequested();
                        if (closed || active != stop) throw new OperationCanceledException();
                        page.Owner = owner;
                        visible = page;
                        return page;
                    }
                }
                finally
                {
                    lock (gate)
                    {
                        if (active == stop) active = null;
                        stop.Dispose();
                    }
                }
            });
            previous = next;
            return next;
        }
    }

    // The UI must recheck after awaiting: a later selection can arrive while
    // the caller's continuation is queued to the window message pump.
    internal bool IsCurrent(CameraPage page, StatusReply status, string fingerprint)
    {
        lock (gate)
        {
            return !closed && page != null && page == visible && status != null && status.Ok &&
                   page.Query.Archive == status.ArchiveId && page.Query.Revision == status.Revision &&
                   page.Query.Fingerprint == fingerprint && client.IsRunning;
        }
    }

    internal void Cancel()
    {
        lock (gate)
        {
            visible = null;
            if (active != null) active.Cancel();
        }
    }

    public void Dispose()
    {
        lock (gate)
        {
            closed = true;
            visible = null;
            if (active != null) active.Cancel();
        }
    }
}
