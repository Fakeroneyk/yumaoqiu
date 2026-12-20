// Exercise the production close gate on a serial message queue. Does not
// create a window, browser, pipe or archive. Native prompt checks are separate.
using System;
using System.Collections.Concurrent;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class QualityExitTests
{
    sealed class Loop : SynchronizationContext
    {
        readonly BlockingCollection<Action> jobs = new BlockingCollection<Action>();
        public override void Post(SendOrPostCallback callback, object state)
        {
            jobs.Add(() => callback(state));
        }
        internal void Step()
        {
            Action next;
            if (!jobs.TryTake(out next, 8000)) throw new TimeoutException();
            next();
        }
        internal void Finish(Task task)
        {
            while (!task.IsCompleted) Step();
            task.GetAwaiter().GetResult();
        }
    }

    static readonly Loop loop = new Loop();
    static readonly QualityExit gate = new QualityExit();
    static int checks;

    static void Check(bool condition)
    {
        if (!condition) throw new InvalidOperationException("check " + (checks + 1));
        checks++;
    }

    static void Exercise(Func<Task<string>> read, bool? dirty, bool discard, bool expected)
    {
        int prompts = 0, exits = 0;
        bool? received = null;
        Check(gate.Defer(CloseReason.UserClosing));
        var operation = gate.Check(read, () => true, warning => {
            prompts++;
            received = warning;
            return discard;
        }, () => {
            // The re-entrant close consumes the approval, even if another
            // FormClosing subscriber vetoes the close and the window survives.
            exits++;
            Check(!gate.Defer(CloseReason.UserClosing));
            Check(gate.Defer(CloseReason.UserClosing));
        });
        Check(gate.Pending && !operation.IsCompleted);
        loop.Finish(operation);
        Check(prompts == (dirty.HasValue ? 1 : 0) && dirty == received);
        Check(exits == (expected ? 1 : 0));
        Check(!gate.Pending && gate.Defer(CloseReason.UserClosing));
    }

    static void States()
    {
        Check(!gate.Defer(CloseReason.UserClosing));
        gate.Arm();
        gate.Arm();
        Check(gate.Defer(CloseReason.UserClosing));
        Check(!gate.Defer(CloseReason.WindowsShutDown));
        Check(!gate.Defer(CloseReason.TaskManagerClosing));
        Check(!gate.Defer(CloseReason.ApplicationExitCall));
        Exercise(() => Task.FromResult("false"), null, false, true);
        Exercise(() => Task.FromResult("true"), true, false, false);
        Exercise(() => Task.FromResult("true"), true, true, true);
        Console.WriteLine("states");
    }

    static void Unknown()
    {
        foreach (var invalid in new[] { null, "null", "", "0", "FALSE", "false ", "\"false\"", "{}", "[]" })
            Exercise(() => Task.FromResult(invalid), false, false, false);
        Exercise(() => Task.FromResult("null"), false, true, true);
        Exercise(() => null, false, false, false);
        Exercise(() => { throw new InvalidOperationException(); }, false, false, false);
        var task = new TaskCompletionSource<string>();
        task.SetException(new InvalidOperationException());
        Exercise(() => task.Task, false, false, false);
        task = new TaskCompletionSource<string>();
        task.SetCanceled();
        Exercise(() => task.Task, false, false, false);
        bool attempted = false;
        loop.Finish(gate.Check(() => Task.FromResult("true"), () => true,
            dirty => { attempted = true; throw new InvalidOperationException(); }, () => Check(false)));
        Check(attempted && !gate.Pending && gate.Defer(CloseReason.UserClosing));
        Console.WriteLine("unknown");
    }

    static void Reentry()
    {
        var read = new TaskCompletionSource<string>();
        int prompts = 0, exits = 0;
        Action again = () => {
            Check(gate.Pending && gate.Defer(CloseReason.UserClosing));
            var duplicate = gate.Check(() => Task.FromResult("false"), () => true,
                d => { prompts++; return true; }, () => exits++);
            Check(duplicate.IsCompleted && !duplicate.IsFaulted);
            Check(!gate.Defer(CloseReason.WindowsShutDown));
        };
        bool returned = false;
        var first = gate.Check(() => read.Task, () => true, d => {
            prompts++;
            again();
            returned = true;
            return false;
        }, () => exits++);
        again();
        loop.Step();
        again();
        read.SetResult("true");
        loop.Finish(first);
        Check(returned && prompts == 1 && exits == 0 && !gate.Pending);
        Console.WriteLine("reentry");
    }

    static void Shutdown()
    {
        // Disposal directly after Close, while waiting for the renderer, in
        // the renderer callback, or while showing an owned modal dialog.
        for (int phase = 0; phase < 4; phase++)
        {
            var read = new TaskCompletionSource<string>();
            int reads = 0, prompts = 0, exits = 0;
            bool active = true;
            var attempt = gate.Check(() => { reads++; return read.Task; }, () => active, d => {
                prompts++;
                active = false;
                return true;
            }, () => exits++);
            if (phase > 0) loop.Step();
            if (phase < 2) active = false;
            read.SetResult(phase == 3 ? "true" : "false");
            if (phase == 2) active = false;
            loop.Finish(attempt);
            Check(reads == (phase == 0 ? 0 : 1));
            Check(prompts == (phase == 3 ? 1 : 0));
            Check(exits == 0 && !gate.Pending);
        }
        Console.WriteLine("shutdown");
    }

    static void Late()
    {
        var old = new TaskCompletionSource<string>();
        Exercise(() => old.Task, false, false, false);
        Check(!old.Task.IsCompleted);
        var fresh = new TaskCompletionSource<string>();
        int exits = 0, prompts = 0;
        var next = gate.Check(() => fresh.Task, () => true,
            d => { prompts++; return false; }, () => exits++);
        loop.Step();
        old.SetResult("false");
        Check(!next.IsCompleted && gate.Pending && exits == 0);
        fresh.SetResult("true");
        loop.Finish(next);
        Check(!gate.Pending && exits == 0 && prompts == 1);
        Exercise(() => Task.FromResult("false"), null, false, true);
        Console.WriteLine("late");
    }

    static void Stalled()
    {
        // The reply wins the race, but its UI continuation misses the deadline.
        bool asked = false, dirty = true;
        var pending = gate.Check(() => Task.FromResult("false"), () => true,
            value => { asked = true; dirty = value; return false; }, () => Check(false));
        loop.Step();
        Check(gate.Pending && !pending.IsCompleted);
        Thread.Sleep(3010);
        loop.Finish(pending);
        Check(asked && !dirty && !gate.Pending);
        Console.WriteLine("stalled");
    }

    public static void Main()
    {
        SynchronizationContext.SetSynchronizationContext(loop);
        States();
        Unknown();
        Reentry();
        Shutdown();
        Late();
        Stalled();
        Console.WriteLine("checks=" + checks);
    }
}
