using System;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32.SafeHandles;

// A single in-memory permission, issued by the trusted host after consent.
// Neither a renderer nor a worker can mint or reset the permission.
internal sealed class SendLease : IDisposable
{
    readonly object sync = new object();
    readonly SendBoundary scope = new SendBoundary();
    readonly PrivacyPolicy policy;
    readonly string archive;
    readonly long generation;
    SafeFileHandle process;
    int started;
    bool disposed, accepted, failed, possible;
    volatile bool cancelled;
    int references = 1; // owner, plus concurrent revocations holding the native handles

    SendLease(PrivacyPolicy policy, string archive, long generation)
    {
        this.policy = policy;
        this.archive = archive;
        this.generation = generation;
    }

    internal static SendLease Create(PrivacyPolicy policy, string archiveId, long generation,
                                     long deadline, byte[] body, string binding)
    {
        if (policy == null || generation <= 0 || !SendBoundary.LiveDeadline(deadline) ||
            body == null || body.Length == 0 || body.Length > SendBoundary.Limit ||
            binding == null || !Regex.IsMatch(binding, @"\A[0-9a-f]{64}\z") ||
            policy.RelaxedGeneration(archiveId) != generation) return null;
        var lease = new SendLease(policy, archiveId, generation);
        try
        {
            lease.scope.Initialize(policy, generation, deadline, body, binding);
            if (lease.Valid) return lease;
        }
        catch (Exception) { }
        lease.scope.Dispose();
        return null;
    }

    internal bool Start(string siblingFile, string isolatedFolder, byte[] expectedSha256)
    {
        if (Interlocked.Exchange(ref started, 1) != 0) return false;
        try
        {
            if (!Valid) throw new InvalidOperationException();
            var child = SendProcess.Launch(siblingFile, isolatedFolder, expectedSha256, IsLive, delegate(SafeFileHandle target)
            {
                // Image checks and process creation can take time. Re-evaluate
                // disk, session and deadline before handing out a single byte.
                if (!Valid) throw new InvalidOperationException();
                lock (sync)
                {
                    if (disposed || cancelled) throw new InvalidOperationException();
                    return scope.HandOff(target);
                }
            });
            lock (sync)
            {
                if (disposed) { child.Dispose(); return false; }
                process = child;
                var verifier = new Thread(VerifyRequests) { IsBackground = true };
                verifier.Start();
                return !cancelled;
            }
        }
        catch (Exception)
        {
            lock (sync)
            {
                failed = true;
                if (!disposed) Cancel();
            }
            return false;
        }
    }

    bool IsLive()
    {
        lock (sync)
            return !disposed && !cancelled && !failed && scope.Guard(null) == SendOutcome.Pending;
    }

    // Each connection attempt and each short application write has an
    // independent file-integrity check. No cancellation lock covers disk I/O.
    void VerifyRequests()
    {
        try
        {
            while (!Finished)
            {
                if (!scope.CheckRequested()) continue;
                if (policy.RelaxedGeneration(archive) != generation) return;
                lock (sync)
                {
                    if (disposed || cancelled || scope.Guard(null) != SendOutcome.Pending) return;
                    scope.Acknowledge();
                }
            }
        }
        catch (Exception) { Cancel(); }
    }

    // The child must both signal completion on this specific receipt and
    // terminate normally. An interrupted child cannot supply a usable reply.
    SendOutcome Result()
    {
        if (failed) return SendOutcome.Failed;
        if (process == null) return SendOutcome.Pending;
        int wait = SendProcess.WaitForSingleObject(process, 0);
        var result = (SendOutcome)scope.Progress.Read(SendBoundary.Outcome);
        if (wait == SendProcess.Timeout)
            return result == SendOutcome.Completed ? SendOutcome.Pending : result;
        int code;
        if (wait != 0 || !SendProcess.GetExitCodeProcess(process, out code))
            return SendOutcome.Failed;
        if (result == SendOutcome.Completed)
            return code == 0 && scope.Progress.Read(SendBoundary.Claimed) == 1 &&
                   scope.Progress.Read(SendBoundary.Possible) == 1
                   ? SendOutcome.Completed : SendOutcome.Failed;
        if (result == SendOutcome.Expired || result == SendOutcome.Revoked ||
            result == SendOutcome.Cancelled) return result;
        return SendOutcome.Failed;
    }

    internal bool Finished
    {
        get
        {
            lock (sync)
                return disposed || failed || (process != null &&
                       SendProcess.WaitForSingleObject(process, 0) != SendProcess.Timeout);
        }
    }

    internal SendOutcome Outcome
    {
        get
        {
            lock (sync)
            {
                if (cancelled || disposed) return SendOutcome.Cancelled;
                return scope.Guard(Result);
            }
        }
    }

    internal bool Valid
    {
        get
        {
            lock (sync) if (disposed || cancelled || accepted || failed) return false;
            // Do not block Cancel on filesystem verification.
            if (policy.RelaxedGeneration(archive) != generation) return false;
            lock (sync)
            {
                if (disposed || cancelled || accepted || failed) return false;
                var result = scope.Guard(Result);
                return result == SendOutcome.Pending || result == SendOutcome.Completed;
            }
        }
    }

    internal bool Complete
    {
        get { return Outcome == SendOutcome.Completed; }
    }

    internal bool MayHaveSent
    {
        get
        {
            lock (sync) return disposed ? possible : scope.Progress.Read(SendBoundary.Possible) != 0;
        }
    }

    internal bool TryAccept()
    {
        lock (sync)
        {
            if (disposed || cancelled || accepted || failed) return false;
            return scope.Guard(delegate
            {
                var result = Result();
                if (result == SendOutcome.Completed) accepted = true;
                return result;
            }) == SendOutcome.Completed;
        }
    }

    void ReleaseBoundary()
    {
        if (Interlocked.Decrement(ref references) == 0) scope.Dispose();
    }

    // Revocation must never queue behind handoff, status checks or disposal.
    // Pin both native handles across the bounded policy wait, event signal and
    // mutex release. A concurrent caller cannot return on an intent to cancel.
    internal void Cancel()
    {
        int count;
        do
        {
            count = Volatile.Read(ref references);
            if (count == 0 || cancelled) return;
        }
        while (Interlocked.CompareExchange(ref references, checked(count + 1), count) != count);
        try
        {
            if (cancelled) return;
            scope.Cancel();
            cancelled = true;
        }
        finally { ReleaseBoundary(); }
    }

    public void Dispose()
    {
        lock (sync)
        {
            if (disposed) return;
            Cancel();
            possible = scope.Progress.Read(SendBoundary.Possible) != 0;
            disposed = true;
            if (process != null) process.Dispose();
            ReleaseBoundary();
        }
    }
}
