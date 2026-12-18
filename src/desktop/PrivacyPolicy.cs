using System;
using System.Globalization;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;

// Only an active writer in this desktop session can request a relaxation.
// Changing this preference can never create a transmission capability.
internal sealed class PrivacyPolicy : IDisposable
{
    enum Mode { Failed, Protected, Relaxed, Confirming, Tightening, Relaxing }

    sealed class State
    {
        internal long Generation;
        internal Mode Phase;
        internal Guid Owner, Actor;
        internal byte[] Fingerprint;

        internal bool Pending
        {
            get { return Phase == Mode.Confirming || Phase == Mode.Tightening || Phase == Mode.Relaxing; }
        }

        internal void Move(Mode next, Guid actor)
        {
            if (Generation >= 9007199254740991L) throw new InvalidDataException();
            ++Generation;
            Phase = next;
            Actor = actor;
        }

        internal void Fail()
        {
            if (Phase != Mode.Failed) Move(Mode.Failed, Guid.Empty);
        }

        internal bool Matches(State ticket)
        {
            return Owner != Guid.Empty && Owner == ticket.Owner && Actor == ticket.Actor &&
                   Generation == ticket.Generation && Pending && Phase == ticket.Phase;
        }

        internal bool SameLog(State before)
        {
            if (Fingerprint == null || before.Fingerprint == null)
                return Fingerprint == before.Fingerprint;
            return Fingerprint.SequenceEqual(before.Fingerprint);
        }

        internal string Json(Guid caller, string notice)
        {
            bool canRelax = Phase == Mode.Protected && Owner == caller;
            bool saved = Phase != Mode.Failed;
            return "{\"type\":\"privacy\",\"enabled\":" + Bool(Phase != Mode.Relaxed) +
                ",\"generation\":" + Generation.ToString(CultureInfo.InvariantCulture) +
                ",\"canRelax\":" + Bool(canRelax) + ",\"pending\":" + Bool(Pending) +
                ",\"saved\":" + Bool(saved) + ",\"notice\":\"" + (saved ? notice : "failed") + "\"}";
        }

        static string Bool(bool b) { return b ? "true" : "false"; }

        internal static State Load(MemoryMappedViewAccessor view)
        {
            State s = new State();
            s.Generation = view.ReadInt64(0);
            s.Phase = (Mode)view.ReadInt32(8);
            s.Owner = new Guid(Bytes(view, 12, 16));
            s.Actor = new Guid(Bytes(view, 28, 16));
            if (view.ReadBoolean(44)) s.Fingerprint = Bytes(view, 45, 32);
            if (s.Generation < 0 || s.Generation > 9007199254740991L ||
                !Enum.IsDefined(typeof(Mode), s.Phase))
                throw new InvalidDataException();
            return s;
        }

        static byte[] Bytes(MemoryMappedViewAccessor view, int at, int length)
        {
            byte[] bytes = new byte[length];
            if (view.ReadArray(at, bytes, 0, length) != length) throw new InvalidDataException();
            return bytes;
        }

        internal void Save(MemoryMappedViewAccessor view)
        {
            view.Write(0, Generation);
            view.Write(8, (int)Phase);
            view.WriteArray(12, Owner.ToByteArray(), 0, 16);
            view.WriteArray(28, Actor.ToByteArray(), 0, 16);
            view.Write(44, Fingerprint != null);
            if (Fingerprint != null) view.WriteArray(45, Fingerprint, 0, 32);
        }
    }

    readonly object lifetime = new object();
    readonly Guid window = Guid.NewGuid();
    PrivacyStateLog log;
    string archive;
    string global;
    Mutex gate;
    EventWaitHandle alive, leader, stop;
    MemoryMappedFile shared;
    MemoryMappedViewAccessor view;
    long seen;
    bool disposed, saving;

    PrivacyPolicy() { }

    internal static PrivacyPolicy Open(string work, string archiveId, bool readOnly)
    {
        PrivacyPolicy policy = new PrivacyPolicy();
        try
        {
            policy.log = new PrivacyStateLog(work, archiveId);
            policy.archive = archiveId;
            policy.global = @"Global\" + policy.log.Key;
            policy.stop = new EventWaitHandle(false, EventResetMode.ManualReset, policy.global + ".stop");
            policy.gate = new Mutex(false, policy.global + ".state");
            policy.alive = new EventWaitHandle(false, EventResetMode.ManualReset,
                                                policy.LiveName(policy.window));
            policy.shared = MemoryMappedFile.CreateOrOpen(@"Local\" + policy.log.Key, 128);
            policy.view = policy.shared.CreateViewAccessor(0, 128);
            if (!readOnly) policy.BeginSession();
        }
        catch (Exception)
        {
            policy.Trip();
            policy.Dispose();
        }
        return policy;
    }

    string LiveName(Guid id) { return global + "." + id.ToString("N"); }

    static bool Exists(string name)
    {
        try
        {
            using (EventWaitHandle marker = EventWaitHandle.OpenExisting(name)) return true;
        }
        catch (WaitHandleCannotBeOpenedException) { return false; }
    }

    void Trip()
    {
        if (stop != null) stop.Set();
    }

    // Only short in-memory transitions occur inside this mutex. In particular,
    // neither consent nor disk I/O can delay a concurrent tightening here.
    State Access(Action<State> change, bool receipt = false)
    {
        lock (lifetime)
        {
            State fallback = new State { Generation = seen };
            if (view == null || (disposed && !receipt)) return fallback;
            try
            {
                bool abandoned = false;
                try
                {
                    if (!gate.WaitOne(250)) throw new TimeoutException();
                }
                catch (AbandonedMutexException) { abandoned = true; }
                try
                {
                    State s = State.Load(view);
                    if (s.Generation < seen) throw new InvalidDataException();
                    if (s.Owner != Guid.Empty && !Exists(LiveName(s.Owner)))
                        s.Owner = Guid.Empty;
                    if (s.Owner == Guid.Empty)
                    {
                        // A writer in a different desktop session cannot share
                        // this local mapping. Signal it through the global stop.
                        if (Exists(global + ".leader")) Trip();
                        s.Fail();
                    }
                    if (abandoned || stop.WaitOne(0) ||
                        (s.Pending && (s.Actor == Guid.Empty || !Exists(LiveName(s.Actor)))) ||
                        (s.Fingerprint == null && s.Phase != Mode.Tightening))
                        s.Fail();
                    if (change != null) change(s);
                    s.Save(view);
                    seen = s.Generation;
                    return disposed ? new State { Generation = seen } : s;
                }
                finally { gate.ReleaseMutex(); }
            }
            catch (Exception)
            {
                Trip();
                return fallback;
            }
        }
    }

    void BeginSession()
    {
        State start = Access(delegate(State s)
        {
            bool first;
            leader = new EventWaitHandle(false, EventResetMode.ManualReset, global + ".leader", out first);
            if (!first)
            {
                leader.Dispose();
                leader = null;
                throw new InvalidDataException();
            }
            stop.Reset();
            s.Owner = window;
            s.Fingerprint = null;
            s.Move(Mode.Tightening, window);
        });
        if (start.Owner == window) Persist(start);
    }

    State Current()
    {
        State first = Access(null);
        if (first.Phase == Mode.Failed || first.Phase == Mode.Tightening ||
            first.Phase == Mode.Relaxing) return first;
        bool valid = false;
        try { valid = log.Matches(first.Fingerprint); }
        catch (Exception) { }
        return Access(delegate(State s)
        {
            if (!valid && s.Owner == first.Owner && s.Generation == first.Generation)
                s.Fail();
        });
    }

    internal string Inspect() { return Current().Json(window, "ready"); }

    // Never grant from a UI snapshot. Verify disk outside the short mutex
    // and identify the live writer, including the specific archive.
    internal long RelaxedGeneration(string archiveId)
    {
        if (archive == null || archive != archiveId) return -1;
        State s = Current();
        return s.Phase == Mode.Relaxed && s.Owner == window && s.Fingerprint != null
            ? s.Generation : -1;
    }

    // The caller duplicates existing handles under the same mutex used by
    // TightenAsync. No payload or single-use authority goes in this view.
    internal bool CaptureSend(long generation,
        Action<Guid, SafeHandle, SafeHandle, SafeHandle> capture)
    {
        bool captured = false;
        State state = Access(delegate(State s)
        {
            if (s.Owner != window || s.Generation != generation || s.Phase != Mode.Relaxed) return;
            capture(window, shared.SafeMemoryMappedFileHandle, gate.SafeWaitHandle, stop.SafeWaitHandle);
            captured = true;
        });
        return captured && state.Phase == Mode.Relaxed;
    }

    // Read-only projection of State.Load. Only called with the policy mutex
    // held and a read-only mapping of the policy that granted the request.
    internal static bool StillRelaxed(IntPtr data, Guid owner, long generation)
    {
        if (owner == Guid.Empty || generation <= 0 || Marshal.ReadInt64(data, 0) != generation ||
            Marshal.ReadInt32(data, 8) != (int)Mode.Relaxed || Marshal.ReadByte(data, 44) != 1)
            return false;
        byte[] bytes = owner.ToByteArray();
        for (int i = 0; i < bytes.Length; i++)
            if (Marshal.ReadByte(data, 12 + i) != bytes[i] || Marshal.ReadByte(data, 28 + i) != 0)
                return false;
        return true;
    }

    internal Task<string> TightenAsync()
    {
        State ticket = Access(delegate(State s)
        {
            if (s.Owner == Guid.Empty) return;
            s.Move(Mode.Tightening, window);
            stop.Reset();
        });
        return Queue(ticket);
    }

    internal Task<string> RelaxAsync(Func<bool> confirm)
    {
        State request = Access(null);
        State before = Current();
        if (before.Phase != Mode.Protected || before.Owner != window || confirm == null)
            return Task.FromResult(before.Json(window, "denied"));
        bool started = false;
        State prompt = Access(delegate(State s)
        {
            if (s.Phase != Mode.Protected || s.Owner != window || s.Generation != request.Generation)
                return;
            s.Move(Mode.Confirming, window);
            started = true;
        });
        if (!started || prompt.Phase != Mode.Confirming)
            return Task.FromResult(prompt.Json(window, "denied"));

        bool yes;
        try { yes = confirm(); }
        catch (Exception)
        {
            return Task.FromResult(Fail(prompt));
        }

        bool accepted = false;
        State next = Access(delegate(State s)
        {
            if (!s.Matches(prompt)) return;
            accepted = true;
            s.Move(yes ? Mode.Relaxing : Mode.Protected, yes ? window : Guid.Empty);
        });
        if (!accepted || !yes)
            return Task.FromResult(next.Json(window, accepted ? "cancelled" : "denied"));
        return Queue(next);
    }

    Task<string> Queue(State ticket)
    {
        if (!ticket.Pending || ticket.Actor != window)
            return Task.FromResult(ticket.Json(window, "denied"));
        return Task.Run(delegate { return Persist(ticket); });
    }

    string Fail(State ticket)
    {
        State now = Access(delegate(State s) { if (s.Matches(ticket)) s.Fail(); });
        return now.Json(window, "denied");
    }

    string Persist(State ticket)
    {
        try
        {
            using (Mutex disk = new Mutex(false, log.DiskKey))
            {
                try
                {
                    if (!disk.WaitOne(5000)) return Fail(ticket);
                }
                catch (AbandonedMutexException) { /* Validate the entire log below. */ }
                try { return Save(ticket); }
                finally { disk.ReleaseMutex(); }
            }
        }
        catch (Exception) { return Fail(ticket); }
    }

    // The disk mutex admits exactly one save at a time. Keep the mapping
    // alive for its receipt only, never the window's consent or authority.
    string Save(State ticket)
    {
        State before;
        lock (lifetime)
        {
            before = Access(null);
            if (!before.Matches(ticket)) return before.Json(window, "denied");
            saving = true;
        }
        try
        {
            bool enabled = ticket.Phase == Mode.Tightening;
            bool published = false;
            State result = before;
            log.Save(before.Fingerprint, enabled, delegate(byte[] digest)
            {
                result = Access(delegate(State s)
                {
                    if (s.Owner != ticket.Owner) return;
                    if (!s.SameLog(before)) { s.Fail(); return; }
                    // Every subsequent save must check the exact verified append.
                    // An obsolete or closed writer may never publish a mode.
                    s.Fingerprint = digest;
                    if (disposed || !s.Matches(ticket)) return;
                    s.Move(enabled ? Mode.Protected : Mode.Relaxed, Guid.Empty);
                    published = true;
                }, receipt: true);
            });
            return result.Json(window, published ? "changed" : "denied");
        }
        finally
        {
            lock (lifetime)
            {
                saving = false;
                if (disposed) CloseStorage();
            }
        }
    }

    void CloseStorage()
    {
        if (view != null) view.Dispose();
        view = null;
        if (shared != null) shared.Dispose();
        if (gate != null) gate.Dispose();
        if (stop != null) stop.Dispose();
    }

    public void Dispose()
    {
        lock (lifetime)
        {
            if (disposed) return;
            Access(delegate(State s)
            {
                if (s.Owner == window)
                {
                    s.Owner = Guid.Empty;
                    s.Fail();
                }
                else if (s.Actor == window) s.Fail();
            });
            disposed = true;
            if (alive != null) alive.Dispose();
            if (leader != null) leader.Dispose();
            if (!saving) CloseStorage();
        }
    }
}
