// Compiled only in the isolated test domain. The actual package, core process,
// resource handler and controller remain responsible for every request/reply.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

internal static partial class PlaybackWindow
{
    static readonly List<object> TransferResults = new List<object>();
    static readonly HashSet<string> Addresses = new HashSet<string>(StringComparer.Ordinal);
    static Transfer trace;

    static object Field(object obj, string name)
    {
        return obj.GetType().GetField(name, Private).GetValue(obj);
    }

    static string Digest(byte[] bytes)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }

    sealed class Transfer
    {
        internal readonly bool Interrupt;
        readonly Stopwatch watch = Stopwatch.StartNew();
        readonly List<object> blocks = new List<object>();
        readonly List<long[]> lookups = new List<long[]>();
        readonly List<byte[]> arrays = new List<byte[]>();
        readonly List<int[]> pages = new List<int[]>();
        readonly List<int[]> commands = new List<int[]>();
        readonly List<int[]> pictures = new List<int[]>();
        readonly TaskCompletionSource<bool> waiting = new TaskCompletionSource<bool>();
        readonly ManualResetEventSlim resume = new ManualResetEventSlim(false);
        object owner;
        string uri;
        int seq, deliveries, status, releases, rejected;
        long length = -1;
        long opened, requested, delivered, response, release, paused, clicked, resumed;
        Stream retained;
        byte[] assembled;
        bool empty;
        Task<Stream> content;

        internal Transfer(bool interrupt) { Interrupt = interrupt; }
        long Now { get { return watch.ElapsedTicks * 1000000 / Stopwatch.Frequency; } }

        internal void Command(Form form, string message)
        {
            if (message.StartsWith("library.sample:", StringComparison.Ordinal))
            {
                Check(owner == null);
                opened = Now;
                seq = Int32.Parse(message.Split(':')[1]);
                owner = Field(form, "playback");
                Check(owner != null && (int)owner.GetType().GetProperty("Sequence", Private).GetValue(owner) == seq);
            }
            if (message.StartsWith("library.frame:", StringComparison.Ordinal))
            {
                commands.Add(message.Split(':').Skip(1).Select(Int32.Parse).ToArray());
            }
            if (message.StartsWith("library.release:", StringComparison.Ordinal))
            {
                Check(message == "library.release:" + seq && (bool)Field(owner, "stopped"));
                releases++;
                release = Now;
            }
        }

        // Attach after ServeSample has enqueued the real WebView deferral, on
        // the same UI dispatch. Do not turn a cancelled request into a success.
        internal void Requested(CoreWebView2WebResourceRequestedEventArgs e)
        {
            Check(requested == 0 && owner != null);
            requested = Now;
            uri = e.Request.Uri;
            Check(uri == (string)owner.GetType().GetProperty("Uri", Private).GetValue(owner));
            Check(Addresses.Add(uri));
            var field = owner.GetType().GetField("exchange", Private);
            var factory = typeof(Transfer).GetMethod("Wrap", Private)
                .MakeGenericMethod(field.FieldType.GetGenericArguments());
            field.SetValue(owner, factory.Invoke(this, new[] { field.GetValue(owner) }));
            var queue = (System.Collections.IEnumerable)Field(owner, "queue");
            object item = queue.Cast<object>().Single();
            var respond = item.GetType().GetField("Respond", Private);
            var original = (Delegate)respond.GetValue(item);
            Action<object,object> tap = (range, body) => {
                deliveries++;
                if (range == null && body == null) rejected++;
                if (body != null)
                {
                    retained = (Stream)body;
                    assembled = (byte[])Field(body, "content");
                }
                original.DynamicInvoke(range, body);
                delivered = Now;
                var answer = e.Response;
                status = answer.StatusCode;
                Check(answer.Headers.GetHeader("Cache-Control") == "no-store");
                length = Int64.Parse(answer.Headers.GetHeader("Content-Length"));
                if (Interrupt)
                {
                    empty = answer.Content == null;
                    Check(status == 403 && length == 0 && empty);
                }
                else Check(status == 206 && range != null && body != null && length > 524288 &&
                           assembled != null && assembled.Length == length && Array.Exists(assembled, b => b != 0));
            };
            respond.SetValue(item, tap);
        }

        Func<T,U> Wrap<T,U>(Func<T,U> original)
        {
            return request => {
                string op = (string)Field(request, "Command");
                long begin = Now;
                U reply = original(request);
                long end = Now;
                if (op == "read")
                {
                    byte[] data = (byte[])Field(reply, "Data");
                    try
                    {
                        long offset = (long)Field(request, "Offset");
                        int count = (int)Field(request, "Count");
                        Check((bool)Field(reply, "Ok") && data != null && count == data.Length);
                        Check((long)Field(reply, "Offset") == offset && (int)Field(reply, "Count") == count);
                        Check(arrays.All(a => Array.TrueForAll(a, b => b == 0)));
                        Check(Array.Exists(data, b => b != 0));
                        arrays.Add(data);
                        blocks.Add(new { offset, count, begin, end, digest = Digest(data) });
                        if (Interrupt && blocks.Count == 2)
                        {
                            // The second real reply is in hand. The assembler has
                            // consumed block one and has not yet received block two.
                            paused = Now;
                            waiting.TrySetResult(true);
                            Check(resume.Wait(8000));
                            resumed = Now;
                        }
                    }
                    catch
                    {
                        // The caller has not received this reply and cannot wipe it.
                        if (data != null) Array.Clear(data, 0, data.Length);
                        throw;
                    }
                }
                else if (op == "frame")
                {
                    Check((bool)Field(reply, "Ok") && (int)Field(reply, "Stream") == 0);
                    long ticks = (long)Field(request, "Ticks");
                    Check(ticks == (long)Field(reply, "Ticks"));
                    lookups.Add(new long[] { ticks, (long)Field(reply, "Pts"), begin, end });
                }
                return reply;
            };
        }

        internal void Response(CoreWebView2WebResourceResponseReceivedEventArgs e)
        {
            Check(e.Request.Uri == uri && response == 0);
            response = Now;
            Check(e.Response.StatusCode == (Interrupt ? 403 : 206));
            if (!Interrupt) content = e.Response.GetContentAsync();
        }

        internal async Task Save(string name)
        {
            Check(content != null && await Task.WhenAny(content, Task.Delay(4000)) == content);
            using (var stream = await content)
            using (var file = new FileStream(name + ".mp4", FileMode.CreateNew, FileAccess.Write))
            {
                Check(stream != null);
                await stream.CopyToAsync(file);
                Check(file.Length > 524288 && file.Length < 8388608);
            }
        }

        internal async Task Picture(string label, int index, int target)
        {
            if (target > 0) await Seek(target);
            pictures.Add(await Visible(index, target));
            await Capture(label, 0, index, 0, true);
            var observed = await Timing(index, target);
            Check(observed.Length == 10 && observed[0] == seq);
            pages.Add(observed);
        }

        internal async Task CancelInFlight()
        {
            try
            {
                await Click("sampleOpen");
                stage = "second-block";
                Check(await Task.WhenAny(waiting.Task, Task.Delay(32000)) == waiting.Task);
                await Expect("still-loading", "v && !v.readyState && panel.dataset.state==='loading'" +
                    " && q.generation===" + seq + " && enabled('sampleClose') && (q.current=v,true)");
                Check(deliveries == 0 && blocks.Count == 2 && !(bool)Field(owner, "stopped"));
                clicked = Now;
                await Click("sampleClose");
                var timer = Stopwatch.StartNew();
                while (releases == 0 && timer.ElapsedMilliseconds < 3000) await Task.Delay(10);
                stage = "rejection";
                Check(deliveries == 1 && status == 403 && rejected == 1 && releases == 1);
                Check((bool)Field(owner, "stopped") && resumed == 0);
                await Expect("closing", "!v && !p.textContent.trim() && panel.dataset.state==='closing'");
            }
            finally { resume.Set(); }
            await Expect("closed-after-read", "panel.dataset.state==='idle' && enabled('sampleOpen')");
            await CheckCleared("mid-transfer");
        }

        internal void Finish(Form form)
        {
            Check(Field(form, "playback") == null && deliveries == 1 && releases == 1);
            Check((bool)Field(owner, "stopped") && owner.GetType().GetProperty("Uri", Private).GetValue(owner) == null);
            Check(!((System.Collections.IEnumerable)Field(owner, "streams")).Cast<object>().Any());
            Check(arrays.All(a => Array.TrueForAll(a, b => b == 0)));
            if (Interrupt)
            {
                Check(paused <= clicked && clicked < delivered && delivered <= release && release < resumed);
                Check(empty && retained == null && assembled == null);
            }
            else
            {
                Check(delivered > 0 && response >= delivered && release > response && rejected == 0);
                Check(retained != null && !retained.CanRead && !retained.CanSeek && Field(retained, "content") == null);
                Check(assembled != null && Array.TrueForAll(assembled, b => b == 0));
            }
            TransferResults.Add(new {
                seq, cancel = Interrupt, opened, requested, delivered, response, release, paused, clicked, resumed, finished = Now,
                blocks, lookups, commands, pages, pictures, deliveries, releases, status, rejected, length,
                muted = view.CoreWebView2.IsMuted, wiped = arrays.Count, empty,
                revokedBytes = assembled == null ? 0 : assembled.Length
            });
            resume.Dispose();
        }
    }

    static async Task StartTransfer()
    {
        firstResponse = 0;
        start = Clock.ElapsedMilliseconds;
        await Expect("start-transfer", "enabled('sampleOpen') && (q.mark=performance.now()," +
            "q.previous=q.generation,e('sampleOpen').click(),true)");
    }

    static void ObserveResponse(CoreWebView2WebResourceResponseReceivedEventArgs e)
    {
        trace.Response(e);
    }

    static async Task Transfers(Form studio)
    {
        var web = view.CoreWebView2;
        web.IsMuted = true;
        Check(web.IsMuted);
        await Observe();
        await Open("first.mp4");
        await InstallTiming();
        web.WebMessageReceived += (s,e) => {
            try
            {
                if (e.Source == Origin && trace != null) trace.Command(studio, e.TryGetWebMessageAsString());
            }
            catch (Exception) { failedCode = -3; }
        };
        web.WebResourceRequested += (s,e) => {
            try
            {
                if (e.Request.Uri.StartsWith(Origin + "sample/", StringComparison.Ordinal)) trace.Requested(e);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("attach " + ex.GetBaseException().GetType().Name);
                failedCode = -4;
            }
        };
        trace = new Transfer(false);
        await StartTransfer();
        await trace.Picture("first", 0, 0);
        await trace.Save("initial");
        await trace.Picture("forward", 3, 600000);
        await trace.Picture("backward", 1, 180000);
        await trace.Picture("late", 5, 1128000);
        await CloseSample();
        trace.Finish(studio);
        trace = new Transfer(true);
        await trace.CancelInFlight();
        trace.Finish(studio);
        trace = new Transfer(false);
        await StartTransfer();
        await trace.Picture("retry", 0, 0);
        await trace.Save("retry");
        await trace.Picture("recover", 4, 840000);
        await trace.Picture("earlier", 2, 360000);
        await CloseSample();
        trace.Finish(studio);
        Check(Addresses.Count == 3 && web.IsMuted);
    }
}
