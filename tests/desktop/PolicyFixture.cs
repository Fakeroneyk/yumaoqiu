// Test-only policy adapter. The app and its end-to-end tests always use PrivacyPolicy.cs.
using System;
using System.Threading.Tasks;

internal sealed class PrivacyPolicy : IDisposable
{
    internal static int Openings, Attempts, Tightens;
    internal int Generation = 1, Approved;
    internal bool Enabled = true, Saved = true, Closed;
    internal bool Defer = false, BreakRead = false, Fail = false;
    internal TaskCompletionSource<bool> Gate = new TaskCompletionSource<bool>();
    bool readOnly, pending;

    internal static PrivacyPolicy Open(string work, string id, bool readOnly)
    {
        Openings++;
        return new PrivacyPolicy {readOnly = readOnly};
    }

    string Snapshot(string notice)
    {
        return "{\"type\":\"privacy\",\"enabled\":" + (Enabled ? "true":"false") +
            ",\"generation\":" + Generation + ",\"canRelax\":" +
            (!readOnly && Enabled && !pending && Saved ? "true":"false") +
            ",\"pending\":" + (pending ? "true":"false") +
            ",\"saved\":" + (Saved ? "true":"false") + ",\"notice\":\"" + notice + "\"}";
    }

    internal string Inspect()
    {
        if (Closed) throw new ObjectDisposedException("policy");
        if (BreakRead) return "{\"path\":\"private\"}";
        return Snapshot(Saved ? "ready":"failed");
    }

    internal async Task<string> TightenAsync()
    {
        Tightens++;
        ++Generation;
        Enabled = pending = true;
        await Task.Delay(30);
        if (Closed) return Snapshot("failed");
        pending = false;
        Saved = !Fail;
        return Snapshot(Saved ? "changed":"failed");
    }

    internal async Task<string> RelaxAsync(Func<bool> confirm)
    {
        Attempts++;
        if (readOnly || pending || !Saved) throw new InvalidOperationException();
        int ticket = ++Generation;
        pending = true;
        bool yes = confirm();
        if (Defer) await Gate.Task;
        if (Closed || ticket != Generation) return Snapshot("denied");
        pending = false;
        if (!yes) return Snapshot("cancelled");
        if (Fail) { Saved = false; return Snapshot("failed"); }
        Enabled = false;
        Approved++;
        Generation++;
        return Snapshot("changed");
    }

    public void Dispose() { Closed = true; }
}
