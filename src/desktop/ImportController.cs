using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class NativePicker
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct Picker
    {
        internal int Size;
        internal IntPtr Owner, Instance;
        internal string Filter;
        internal IntPtr FilterBuffer;
        internal int BufferSize, Index;
        internal IntPtr File;
        internal int Length;
        internal IntPtr Filename;
        internal int FilenameLength;
        internal string Folder, Title;
        internal int Flags;
        internal ushort Offset, Extension;
        internal IntPtr DefaultExtension, Data, Hook, Template, Reserved;
        internal int Extra, FlagsEx;
    }

    [DllImport("comdlg32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetOpenFileName(ref Picker picker);

    [DllImport("comdlg32.dll")]
    static extern int CommDlgExtendedError();

    internal static string Choose(Form owner)
    {
        const int NoRecent = 0x02000000, NoDereference = 0x00100000, Explorer = 0x00080000;
        const int NoNetworkButton = 0x20000, Existing = 0x1800, KeepDirectory = 8, HideReadOnly = 4;
        var input = new Picker {
            Size = Marshal.SizeOf(typeof(Picker)), Owner = owner.Handle,
            Filter = "本机录像 (*.mp4, *.mov)\0*.mp4;*.mov\0\0", Index = 1,
            Length = 32768, Title = "选择要导入的本机录像",
            Flags = NoRecent | NoDereference | Explorer | NoNetworkButton | Existing | KeepDirectory | HideReadOnly
        };
        input.File = Marshal.AllocHGlobal(input.Length * 2);
        try
        {
            Marshal.WriteInt16(input.File, 0);
            if (GetOpenFileName(ref input)) return Marshal.PtrToStringUni(input.File);
            if (CommDlgExtendedError() != 0) throw new IOException();
            return null;
        }
        finally { Marshal.FreeHGlobal(input.File); }
    }
}

// All state changes are on the WinForms thread. The core owns the long-running
// worker. Only one bounded pipe exchange is outstanding at a time.
internal sealed class ImportController
{
    readonly Func<string, string, StatusReply, string, LibraryReply> exchange;
    readonly Func<string> select;
    readonly Func<bool> active;
    readonly Action<string> send;
    readonly Action<bool> deadline;
    readonly Action channelFailed;
    StatusReply archive;
    bool transferring, cancel, listed;
    long seq;
    int offset;
    string ticket;

    internal ImportController(Func<string, string, StatusReply, string, LibraryReply> exchange,
        Func<string> select, Func<bool> active, Action<string> send, Action<bool> deadline,
        Action channelFailed)
    {
        this.exchange = exchange;
        this.select = select;
        this.active = active;
        this.send = send;
        this.deadline = deadline;
        this.channelFailed = channelFailed;
    }

    internal bool Busy { get { return transferring || ticket != null; } }

    static string NewId() { return Guid.NewGuid().ToString("N"); }
    static string N(long value) { return DesktopProtocol.Integer(value); }

    async Task<LibraryReply> Call(string op, string id, string body)
    {
        deadline(true);
        try
        {
            var reply = await Task.Run(() => exchange(op, id, archive, body));
            if (!active()) throw new OperationCanceledException();
            return reply;
        }
        finally { deadline(false); }
    }

    void Notify(LibraryReply r)
    {
        if (!active()) return;
        send("{\"type\":\"import\",\"seq\":" + N(++seq) + ",\"state\":\"" + r.State +
             "\",\"name\":" + DesktopProtocol.FilenameJson(r.Name) + ",\"size\":" + N(r.Size) +
             ",\"free\":" + N(r.Free) + ",\"mode\":\"" + r.Mode + "\",\"phase\":\"" + r.Phase +
             "\",\"done\":" + N(r.Done) + ",\"total\":" + N(r.Total) + ",\"hint\":\"" + r.Hint + "\"}");
    }

    async Task Page(int next)
    {
        var r = await Call("query", NewId(), "{\"offset\":" + N(next) + "}");
        if (r.State == "failed") { Notify(r); return; }
        if (r.Count != archive.RecordingCount || r.Revision != archive.Revision || next != r.Offset)
            throw new InvalidDataException();
        var page = new StringBuilder("{\"type\":\"library\",\"rev\":" + N(r.Revision) +
            ",\"offset\":" + N(next) + ",\"recordings\":" + N(r.Count) + ",\"rows\":[");
        bool first = true;
        foreach (var row in r.Rows)
        {
            if (!first) page.Append(',');
            first = false;
            page.Append("{\"name\":").Append(DesktopProtocol.FilenameJson(row.Name))
                .Append(",\"mode\":\"").Append(row.Mode).Append("\",\"size\":").Append(N(row.Size))
                .Append(",\"fingerprint\":\"").Append(row.Fingerprint).Append("\"}");
        }
        listed = true;
        offset = next;
        send(page.Append("]}").ToString());
    }

    internal void Open(StatusReply status)
    {
        if (Busy || !status.Ok || !active()) return;
        archive = status;
        listed = false;
        Dispatch("open");
    }

    internal void Handle(string action)
    {
        if (!listed || !active() || !DesktopProtocol.LibraryAction(action)) return;
        if (transferring)
        {
            if (action == "library.cancel") cancel = true;
            return;
        }
        if (ticket == null)
        {
            if (action == "library.next" && (long)offset + 20 < archive.RecordingCount ||
                action == "library.prev" && offset >= 20 ||
                action == "library.pick" && !archive.ReadOnly) Dispatch(action);
            return;
        }
        if (action == "library.cancel" || action == "library.import:managed" ||
            action == "library.import:reference") Dispatch(action);
    }

    async void Dispatch(string action)
    {
        transferring = true;
        cancel = false;
        try
        {
            if (action == "open") await Page(0);
            else if (action == "library.prev") await Page(offset-20);
            else if (action == "library.next") await Page(offset+20);
            else if (action == "library.pick") await Pick();
            else await Import(action);
        }
        catch (OperationCanceledException) { if (active()) channelFailed(); }
        catch (Exception) { channelFailed(); }
        finally { transferring = false; }
    }

    async Task Pick()
    {
        // Return from WebMessageReceived before entering the native modal loop.
        await Task.Yield();
        if (!active()) return;
        string file;
        try { file = select(); }
        catch (Exception)
        {
            Notify(new LibraryReply { State = "failed", Hint = "denied" });
            return;
        }
        if (!active()) return;
        if (file == null || cancel)
        {
            Notify(new LibraryReply { State = "cancelled" });
            return;
        }
        string body;
        try { body = DesktopProtocol.SelectionBody(file); }
        catch (EncoderFallbackException)
        {
            Notify(new LibraryReply { State = "failed", Hint = "invalid" });
            return;
        }
        string id = NewId();
        var selected = await Call("prepare", id, body);
        if (selected.State != "failed")
        {
            if (selected.Revision != archive.Revision) throw new InvalidDataException();
            ticket = id;
            if (cancel) { await Import("library.cancel"); return; }
            selected.State = "selected";
            selected.Mode = "managed";
        }
        Notify(selected);
    }

    async Task Import(string action)
    {
        string selection = ticket;
        ticket = null;
        if (action == "library.cancel")
        {
            var stopped = await Call("cancel", NewId(), "{\"operation\":\"" + selection + "\"}");
            if (stopped.State != "failed" && stopped.State != "cancelled") throw new InvalidDataException();
            Notify(stopped);
            return;
        }
        string id = NewId();
        string mode = action == "library.import:managed" ? "managed" : "reference";
        var r = await Call("import", id, "{\"selection\":\"" + selection +
                           "\",\"mode\":\"" + mode + "\",\"player\":null}");
        bool requested = false;
        while (r.State == "running")
        {
            if (r.Revision != archive.Revision) throw new InvalidDataException();
            Notify(r);
            await Task.Delay(120);
            if (!active()) return;
            bool stopping = !requested && cancel;
            requested |= stopping;
            r = await Call(stopping ? "cancel" : "progress", NewId(), "{\"operation\":\"" + id + "\"}");
        }
        if (r.State == "failed" || r.State == "cancelled") { Notify(r); return; }
        bool added = r.State == "added";
        if ((!added && r.State != "duplicate") || r.Revision < archive.Revision ||
            (added && r.Revision == archive.Revision) || r.Count != (long)archive.RecordingCount + (added ? 1 : 0))
            throw new InvalidDataException();
        archive.Revision = r.Revision;
        archive.RecordingCount = r.Count;
        listed = false;
        Notify(r);
        await Page(0);
    }
}
