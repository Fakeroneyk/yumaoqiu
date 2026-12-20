// TEST-222. Non-activating form style for this test executable only. The
// production constructor, WebView resource handler and message listeners run.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

internal sealed partial class StudioWindow
{
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams
    {
        get
        {
            var value = base.CreateParams;
            value.ExStyle |= 0x08000000; // WS_EX_NOACTIVATE
            return value;
        }
    }

    internal sealed class WindowCase : IDisposable
    {
        readonly StudioWindow studio;
        readonly bool reader;
        int finds, opens, commands, closes;
        bool unexpected;
        string grant;
        static string first, second;
        internal static string Stage = "startup";

        // Only observe the host messages. No fixture replies, guessed grants,
        // simulated key handlers or calls into the renderer's controllers.
        const string Watch = @"(()=>{
          const trace=window.test222={last:null,history:0,cancelled:0,bad:false,enter:0,click:0};
          document.addEventListener('keypress',event=>{
            if(event.isTrusted && event.key==='Enter' && event.target.dataset.detail==='scans')trace.enter++;
          },true);
          document.addEventListener('click',event=>{
            if(event.isTrusted && event.target.dataset.detail==='scans')trace.click++;
          },true);
          chrome.webview.addEventListener('message',({data})=>{
            if(data?.type!=='camera')return;
            trace.last=data;
            if(data.state==='history')trace.history++;
            if(data.state==='cancelled')trace.cancelled++;
            if(['archive','fingerprint','path','file','operation','matrix','body'].some(k=>k in data)
                || /[a-f0-9]{64}/.test(JSON.stringify(data))) trace.bad=true;
          });
          return true;
        })()";

        const string Helpers = @"(()=>{
          const e=id=>document.getElementById(id), list=s=>Array.from(document.querySelectorAll(s)),
            visible=x=>!!x?.getClientRects().length, enabled=x=>visible(x)&&!x.disabled,
            t=window.test222, p=t?.last, d=e('cameraDialog'), body=d?.querySelector('.panel-body'),
            active=document.activeElement, status=e('cameraStatus')?.innerText,
            summary=e('cameraSummary')?.innerText, rows=list('#cameraRows > li'),
            openers=list('#recordings .cameraButton'), text=i=>rows[i].innerText,
            detail=(v,name)=>rows.find(r=>r.dataset.revision===String(v))?.querySelector('[data-detail='+name+']'),
            inside=x=>{if(!visible(x))return false;const r=x.getBoundingClientRect();
              return r.left>=-1&&r.top>=-1&&r.right<=innerWidth+1&&r.bottom<=innerHeight+1},
            hit=x=>{if(!inside(x))return false;const r=x.getBoundingClientRect();
              return x.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))},
            focus=x=>{if(!enabled(x))return false;x.scrollIntoView({block:'center',behavior:'instant'});
              x.focus({preventScroll:true});return active!==undefined&&x===document.activeElement&&hit(x)},
            click=x=>focus(x)&&(x.click(),true),
            page=(name,offset,total,parent=null)=>d.open && p?.state==='history' && p.availability==='available' &&
              p.view===name && p.event===parent && p.offset===offset && p.limit===4 && p.total===total &&
              p.rows.length===rows.length && rows.length===Math.min(4,total-offset) &&
              enabled(e('cameraPrev'))===(offset>0) && enabled(e('cameraNext'))===(offset+4<total) &&
              enabled(e('cameraReturn'))===(parent!==null) && enabled(e('cameraClose')) &&
              !enabled(e('cameraCancel')) && (total===0 ||
                e('cameraRange').innerText===(offset+1)+'–'+(offset+rows.length)+' / 共 '+total+' 条'),
            events=(offset,versions,total=11)=>page('events',offset,total) &&
              rows.every((r,i)=>p.rows[i].revision===versions[i]&&r.dataset.revision===String(versions[i])&&
                r.innerText.includes('修订 '+versions[i])),
            pts=i=>9000+i*5000+(Math.min(i,36)%2)*1000,
            section=(n,edges)=>page('sections',n,edges.length-1) && p.rows.every((r,i)=>{
              const a=edges[n+i],b=edges[n+i+1];
              return r.start===a&&r.stop===b&&r.span.first===String(pts(a))&&
                r.span.stop===(b===41?null:String(pts(b)))&&r.ticks===String(pts(b)-pts(a))&&
                text(i).includes('PTS '+pts(a))&&text(i).includes(b===41?'片尾':'PTS '+pts(b));
            });
          return !t?.bad && Boolean(";
        const string Head = "events(0,[16,15,14,13])";
        const string Middle = "events(4,[12,11,10,9])";
        const string Tail = "events(8,[8,6,4])";
        const string Other = "events(0,[7,5],2) && p.summary.head===7 && p.summary.sections===3";
        const string Edges = "[0,7,10,13,20,22,25,31,34,36,41]";

        WindowCase(string path, bool readOnly)
        {
            reader = readOnly;
            studio = new StudioWindow(Path.GetFullPath("profile"), path, false) {
                ShowInTaskbar = false, Opacity = 0, StartPosition = FormStartPosition.Manual,
                Location = new Point(-15000,-15000)
            };
            studio.Activated += delegate { unexpected = true; };
            studio.view.CoreWebView2InitializationCompleted += (s,e) => {
                if (!e.IsSuccess) { unexpected = true; return; }
                var browser = studio.view.CoreWebView2;
                browser.IsMuted = true;
                browser.WebResourceRequested += (sender,args) => {
                    if (args.ResourceContext == CoreWebView2WebResourceContext.Media ||
                        args.Request.Uri.StartsWith(DesktopProtocol.Origin+"sample/", StringComparison.Ordinal))
                        unexpected = true;
                };
                browser.WebMessageReceived += (sender,args) => {
                    var value = args.TryGetWebMessageAsString();
                    if (args.Source != DesktopProtocol.Origin) unexpected = true;
                    if (value == "archive.status" || value == "ui.ready") return;
                    if (Regex.IsMatch(value, @"\Alibrary\.find:\d+:0:::\z")) { ++finds; return; }
                    if (!Regex.IsMatch(value, @"\Acamera\.(open|events|sections|prev|next|back|scans|stable|risks|opinions|anchors|close):\d+:[a-f0-9]{32}(:\d+){0,2}\z"))
                    { unexpected = true; return; }
                    ++commands;
                    if (value.StartsWith("camera.open:", StringComparison.Ordinal))
                    {
                        ++opens;
                        grant = value.Split(':')[2];
                    }
                    if (value.StartsWith("camera.close:", StringComparison.Ordinal)) ++closes;
                };
            };
        }

        static void Check(bool ok, string stage)
        {
            Stage = stage;
            if (!ok) throw new InvalidDataException();
        }

        async Task Expect(string stage, string condition, int timeout = 18000, int openings = 0)
        {
            Stage = stage;
            var timer = Stopwatch.StartNew();
            while (timer.ElapsedMilliseconds < timeout)
            {
                if (unexpected || studio.ended || studio.IsDisposed) throw new InvalidOperationException();
                if (opens >= openings && studio.Trusted() &&
                    await studio.view.ExecuteScriptAsync(Helpers+condition+");})()") == "true")
                    return;
                await Task.Delay(40);
            }
            // Bounded flags only. Never export messages, IDs, contents or paths.
            if (studio.Trusted())
            {
                var state = await studio.view.ExecuteScriptAsync(
                    "[innerWidth,innerHeight,document.querySelectorAll('#cameraRows>li').length," +
                    "+!!document.querySelector('#cameraDialog[open]'),+(window.test222?.bad||false)," +
                    "window.test222?.history||0,window.test222?.cancelled||0,"+
                    "window.test222?.enter||0,window.test222?.click||0].join(' ')");
                if (Regex.IsMatch(state, "^\"[0-9 ]{1,55}\"$")) Console.WriteLine("state "+state.Trim('"'));
            }
            throw new TimeoutException();
        }

        async Task Ready(int count, int revision)
        {
            string access = reader ? "read" : "write";
            await Expect("ready-"+access, "e('mode').dataset.access==='"+access+"' && e('count').textContent==='"+
                count+" 段' && openers.length==="+count+" && openers.every(x=>enabled(x) && x.innerText==='机位历史'"+
                "&& x.previousElementSibling.classList.contains('historyButton')) && e('privacyLabel').textContent==='已开启'"+
                " && enabled(e('importPick'))==="+(reader ? "false" : "true"));
            Check(studio.previous.ReadOnly == reader && studio.previous.Revision == revision &&
                  studio.previous.RecordingCount == count && studio.view.CoreWebView2.IsMuted, "role");
        }

        async Task Start(int count, int revision)
        {
            studio.Show();
            await Ready(count, revision);
            Check(!unexpected && commands == 0 && finds == 0 && studio.imports != null &&
                await studio.view.ExecuteScriptAsync(Watch) == "true", "initial-list");
        }

        Task Click(string id)
        {
            return Expect(id, "click(e('"+id+"'))");
        }

        async Task Key(string name, int code, bool shift = false)
        {
            Stage = "key-"+name;
            // Chromium's rawKeyDown omits the character event that activates
            // a focused button with Enter. Deliver a text-bearing keyDown.
            foreach (string kind in new[] { name == "Enter" ? "keyDown" : "rawKeyDown", "keyUp" })
                await studio.view.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent",
                    "{\"type\":\""+kind+"\",\"key\":\""+name+"\",\"code\":\""+name+
                    "\",\"windowsVirtualKeyCode\":"+code+",\"modifiers\":"+(shift ? 8 : 0)+
                    (kind == "keyDown" ? ",\"text\":\"\\r\",\"unmodifiedText\":\"\\r\"" : "")+"}");
        }

        async Task Open(int index, string fp, bool managed = false)
        {
            int old = opens;
            await Expect("open-"+index, "!d.open && click(openers["+index+"])");
            string shortId = fp.Substring(0,6)+"…"+fp.Substring(58);
            await Expect("identity-"+index, "d.open && e('cameraDigest').textContent.includes('"+shortId+"')"+
                " && e('cameraName').textContent===list('#recordings .filename')["+index+"].textContent"+
                " && e('cameraMode').textContent.includes('"+(managed ? "托管" : "引用")+"')"+
                " && !d.querySelector('input,textarea,select,video,audio,form,a') && e('refresh').disabled"+
                " && !d.innerText.includes('"+fp+"') && !d.innerText.includes('.local')", openings:old+1);
            Check(finds >= 1 && opens == old+1, "bound-once");
        }

        async Task CloseDialog(int index, bool escape = false)
        {
            if (escape) await Key("Escape",27);
            else await Click("cameraClose");
            await Expect("focus-"+index, "!d.open && enabled(openers["+index+"]) && active===openers["+index+"]");
        }

        async Task Detail(int rev, string name, string result)
        {
            await Expect("select-"+name, "click(detail("+rev+",'"+name+"'))");
            await Expect("show-"+name, result+" && active===body");
        }

        async Task Back(int rev, string name, string parent)
        {
            await Click("cameraReturn");
            await Expect("back-"+name, parent+" && active===detail("+rev+",'"+name+"') && hit(active)");
        }

        async Task Browse()
        {
            await Open(1,first);
            await Expect("first-page", Head+" && active===body && p.rev===16 && p.summary.head===16"+
                " && summary.includes('档案版本 16') && summary.includes('本片最新修订 16')"+
                " && d.innerText.includes('只读') && d.innerText.includes('1/60000')"+
                " && text(0).includes('确认') && text(0).includes('PTS 45000')"+
                " && text(1).includes('撤销') && text(1).includes('14') && text(2).includes('已撤销')"+
                " && text(2).includes('PTS 49000') && text(3).includes('调界') && text(3).includes('第 1')"+
                " && text(3).includes('PTS 59000') && text(3).includes('PTS 75000')");
            await Key("Tab",9);
            await Expect("tab", "active!==body && d.contains(active)");
            await Key("Tab",9,true);
            await Expect("shift-tab", "active===body");
            await Click("cameraNext");
            await Expect("second-page", Middle+" && active===body && text(1).includes('精扫')"+
                " && text(2).includes('机位修订 10 后补关联拍摄核对 3 与标定 9，原核对内容未改')"+
                " && text(3).includes('未保留')");
            await Detail(11,"risks","page('risks',0,3,11) && text(0).includes('第 1')"+
                " && text(0).includes('PTS 55000') && text(0).includes('PTS 69000') && text(1).includes('遮挡')");
            await Back(11,"risks",Middle);
            await Detail(11,"opinions","page('opinions',0,3,11) && text(0).includes('PTS 45000')");
            await Back(11,"opinions",Middle);
            await Detail(11,"stable","page('stable',0,0,11) && /无|空|0/.test(status)");
            await Back(11,"stable",Middle);
            await Detail(11,"scans","page('scans',0,3,11) && text(2).includes('片尾')");
            await Back(11,"scans",Middle);
            const string anchors = "page('anchors',0,5,9) && [9000,45000,89000,169000].every((v,i)=>text(i).includes('PTS '+v))";
            await Detail(9,"anchors",anchors);
            await Click("cameraNext");
            await Expect("last-anchor", "page('anchors',4,5,9) && text(0).includes('PTS 209000')");
            await Click("cameraPrev");
            await Expect("first-anchors", anchors);
            await Click("cameraNext");
            await Expect("last-anchor-again", "page('anchors',4,5,9)");
            await Back(9,"anchors",Middle);
            await Click("cameraNext");
            await Expect("third-page", Tail);
            studio.ClientSize = new Size(480,540);
            studio.view.ZoomFactor = 1.5;
            await Expect("zoom", "innerWidth<=325 && innerHeight<=365 && inside(d) && hit(e('cameraClose'))"+
                " && body.scrollHeight>body.clientHeight && body.clientHeight>0 && body.scrollWidth<=body.clientWidth+1"+
                " && d.scrollWidth<=d.clientWidth+1 && focus(detail(4,'scans')) && body.scrollTop>0");
            await Key("Enter",13);
            await Expect("third-child", "t.enter===1 && t.click===1 && page('scans',0,1,4)"+
                " && active===body && text(0).includes('片尾')");
            await Back(4,"scans",Tail);
            await Expect("third-visible", "body.scrollTop>0 && hit(active)");
            studio.view.ZoomFactor = 1;
            studio.ClientSize = new Size(1120,740);
            await Click("cameraPrev");
            await Expect("previous", Middle);
            await Click("cameraSections");
            await Expect("first-sections", "section(0,"+Edges+") && d.innerText.includes('含起点')"+
                " && d.innerText.includes('不含终点') && text(0).includes('00:00:00.600')");
            await Click("cameraNext");
            await Expect("middle-sections","section(4,"+Edges+") && text(1).includes('遮挡')");
            await Click("cameraNext");
            await Expect("end-sections","section(8,"+Edges+") && text(1).includes('片尾')");
            await Click("cameraEvents");
            await Expect("events-again",Head);
            await CloseDialog(1,true);
            Console.WriteLine("reader 11 10 third-parent detail-pages 5 zoom tab shift-tab enter escape");
        }

        async Task OtherRecording()
        {
            await Open(0,second);
            await Expect("other", Other+" && summary.includes('本片最新修订 7') && p.rev===16");
            await Click("cameraSections");
            await Expect("other-sections", "section(0,[0,7,8,41])");
        }

        async Task Cancellation()
        {
            await Open(1,first);
            await Expect("before-cancel", Head);
            // Both clicks occur in one renderer turn, before the progress
            // poll can deliver a page. The core and host still run normally.
            await Expect("cancel-pending", "click(e('cameraNext')) && e('cameraStatus').innerText.includes('正在读取')"+
                " && !e('cameraRows').children.length && click(e('cameraCancel'))"+
                " && e('cameraStatus').innerText.includes('正在取消')");
            await Expect("cancelled","d.open && t.cancelled===1 && p.state==='cancelled' && status.includes('已取消') && !rows.length");
            await CloseDialog(1);
            await OtherRecording();
            await Expect("reused-after-cancel","t.cancelled===1 && section(0,[0,7,8,41])");
            await CloseDialog(0);
            await Open(1,first);
            await Expect("before-close",Head);
            await Expect("close-pending", "click(e('cameraNext')) && enabled(e('cameraCancel')) && click(e('cameraClose'))");
            await Expect("close-drain","!d.open && t.cancelled===2 && active===openers[1] && openers.every(enabled)");
            await Open(0,second);
            await Expect("other-after-drain",Other);
            await CloseDialog(0,true);
            Console.WriteLine("cancel close drain reuse");
        }

        async Task Stale(WindowCase writer)
        {
            await Open(1,first);
            await Expect("before-stale", Head);
            await Click("cameraNext");
            await Expect("second", Middle);
            await Click("cameraNext");
            await Expect("third", Tail);
            await Detail(4,"scans","page('scans',0,1,4)");
            // Deliberately advance the independent writer's library only.
            string body = "{\"fingerprint\":\""+second+"\",\"version\":0,\"labels\":"+
                          "{\"session\":\"YQ==\",\"opponent\":\"\",\"goal\":\"\"}}";
            var updated = await Task.Run(() => writer.studio.client.Library("annotate",Guid.NewGuid().ToString("N"),
                writer.studio.previous,body));
            Check(updated.Revision == 17, "writer-advance");
            await Click("cameraReturn");
            await Expect("stale-parent","p.state==='failed' && p.hint==='stale' && !rows.length"+
                " && status.includes('刷新') && !enabled(e('cameraReturn'))");
            await CloseDialog(1);
            await Click("refresh");
            await Ready(2,17);
            await Open(1,first);
            await Expect("after-refresh", Head+" && p.rev===17 && summary.includes('档案版本 17')"+
                " && summary.includes('本片最新修订 16')");
            await CloseDialog(1);
            Console.WriteLine("stale 16 17 refresh 16");
        }

        async Task Interrupt(string mode)
        {
            int closing = 0, closed = 0;
            studio.FormClosing += (s,e) => {
                if (e.Cancel || e.CloseReason != CloseReason.UserClosing) unexpected = true;
                ++closing;
            };
            studio.FormClosed += delegate { ++closed; };
            await Open(1,first);
            var timer = Stopwatch.StartNew();
            string held = mode+".held", eof = mode+".eof";
            while (!File.Exists(held) && timer.ElapsedMilliseconds < 8000) await Task.Delay(20);
            Check(File.Exists(held) && !File.Exists(eof), "real-query-held");
            await Expect("interruption-pending","d.open && status.includes('正在读取机位历史')"+
                " && !rows.length && t.last===null && enabled(e('cameraCancel'))");
            Check(!unexpected && studio.Trusted() && studio.camera.Pending && studio.failure == null &&
                opens == 1 && commands == 1 && finds == 1 && closing == 0 && closed == 0, "before-interrupt");
            var original = studio.client;
            timer.Restart();
            if (mode == "shutdown") studio.Close();
            else original.Dispose(); // Only this test window's client. Let the host detect the loss.
            while (timer.ElapsedMilliseconds < 8000 &&
                   (!studio.IsDisposed || studio.camera.Pending || !File.Exists(eof))) await Task.Delay(20);
            Check(!unexpected && closing == 1 && closed == 1 && studio.ended && studio.IsDisposed &&
                !studio.camera.Open && !original.IsRunning && original == studio.client && !studio.Trusted() &&
                File.Exists(eof) && commands == 1 && finds == 1, "connection-retired");
            // Depending on message ordering either the request continuation
            // or the host watchdog sees the closed client first.
            Check(mode == "shutdown" ? studio.failure == null :
                studio.failure == "CHANNEL" || studio.failure == "CORE", "exit-diagnostic");
            Console.WriteLine("{0} held EOF closed {1} exit_ms {2}",mode,studio.failure ?? "normal",
                timer.ElapsedMilliseconds);
            // The second service sees the EOF marker and runs the unmodified
            // service entry. A fresh writer must read both recordings again.
            using (var again = new WindowCase(studio.work,false))
            {
                await again.Start(2,16);
                Check(again.studio.previous.ArchiveId == studio.previous.ArchiveId &&
                    again.studio.client != original && !original.IsRunning, "new-owner");
                await again.Open(1,first);
                await again.Expect("interrupt-reopen",Head+" && p.rev===16 && t.history===1");
                await again.CloseDialog(1);
                await again.OtherRecording();
                await again.CloseDialog(0);
                again.Verify(true);
            }
        }

        // Only a separately pinned maximum-axis launcher invokes this mode.
        // Its core reads the original synthetic archive. The form still gets
        // its own disposable profile and local privacy store in this run.
        async Task Maximum()
        {
            await Open(0,first);
            await Task.Delay(600);
            await Expect("max-pending", "status.includes('正在读取机位历史') && !status.includes('%')"+
                " && enabled(e('cameraCancel')) && !rows.length && t.history===0");
            Check(studio.camera.Pending && studio.requestDeadline == 0, "max-deadline");
            var timer = Stopwatch.StartNew();
            await Click("cameraCancel");
            await Expect("max-cancel", "d.open && t.cancelled===1 && t.history===0 && !rows.length"+
                " && p.state==='cancelled' && status.includes('已取消')");
            long cancel = timer.ElapsedMilliseconds;
            Check(!studio.camera.Pending, "max-drained");
            await CloseDialog(0);
            timer.Restart();
            await Open(0,first);
            const string maximum = "events(0,[2],1) && p.rev===2 && p.summary.frames===20000000"+
                " && p.summary.first==='-4611686018427387903' && p.summary.end==='-4611686018407387903'"+
                " && p.summary.stream===4 && summary.includes('-4611686018427387903')"+
                " && summary.replace(/[,\\s]/g,'').includes('20000000')";
            await Expect("max-cold", maximum+" && t.history===1",136000);
            long cold = timer.ElapsedMilliseconds;
            timer.Restart();
            await Detail(2,"scans","page('scans',0,2,2) && p.rows[0].span.first==='-4611686018427387903'"+
                " && p.rows[0].span.stop==='-4611686018427387902' && p.rows[1].span.first===p.rows[0].span.stop"+
                " && p.rows[1].span.stop===null && text(0).includes('PTS -4611686018427387903')"+
                " && text(0).includes('PTS -4611686018427387902') && text(1).includes('片尾')");
            long child = timer.ElapsedMilliseconds;
            timer.Restart();
            await Back(2,"scans",maximum);
            long back = timer.ElapsedMilliseconds;
            await CloseDialog(0);
            Console.WriteLine("max cancel/cold/child/back_ms {0} {1} {2} {3}",cancel,cold,child,back);
        }

        void Verify(bool active)
        {
            Check(!unexpected && !studio.ended && studio.Trusted() && studio.failure == null &&
                (!active || (commands > 0 && opens > 0 && finds > 0)), "window-integrity");
            Console.WriteLine("{0} finds opens closes messages {1} {2} {3} {4}",reader?"reader":"writer",finds,opens,closes,commands);
        }

        public void Dispose()
        {
            try { if (!studio.IsDisposed) studio.Close(); }
            finally { studio.Dispose(); }
        }

        internal static async Task Run(string[] args)
        {
            string mode = args[0];
            Check(Regex.IsMatch(mode,@"\A(offline|reopen|advance|broken|empty|unsupported|max|shutdown|disconnect)\z") &&
                Regex.IsMatch(args[1],@"\A[a-f0-9]{64}\z") && Regex.IsMatch(args[2],@"\A[a-f0-9]{64}\z")
                && (args[1] == args[2]) == (mode=="max"), "inputs");
            first = args[1];
            second = args[2];
            string path = Path.GetFullPath(mode == "reopen" ? "offline" : mode);
            bool single = mode == "empty" || mode == "unsupported";
            using (var writer = new WindowCase(path,false))
            {
                await writer.Start(single || mode == "max" ? 1 : 2,single ? 1 : mode == "max" ? 2 : 16);
                if (mode == "shutdown" || mode == "disconnect")
                {
                    await writer.Interrupt(mode);
                    return;
                }
                if (mode == "max") await writer.Maximum();
                else if (mode == "offline" || mode == "advance")
                {
                    using (var viewer = new WindowCase(path,true))
                    {
                        await viewer.Start(2,16);
                        Check(writer.studio.previous.ArchiveId == viewer.studio.previous.ArchiveId &&
                            writer.studio.slot.Name != viewer.studio.slot.Name, "same-archive");
                        if (mode == "advance") await viewer.Stale(writer);
                        else
                        {
                            await writer.OtherRecording();
                            await viewer.Browse();
                            Check(writer.grant != viewer.grant, "separate-grants");
                            await writer.Expect("unaffected", "section(0,[0,7,8,41])");
                            await writer.CloseDialog(0);
                            await viewer.OtherRecording();
                            await viewer.CloseDialog(0);
                            await writer.Cancellation();
                        }
                        viewer.Verify(true);
                    }
                }
                else if (single)
                {
                    await writer.Open(0,first,mode=="empty");
                    await writer.Expect(mode,"p?.state==='history' && p.availability==='"+mode+"' && !rows.length"+
                        " && !enabled(e('cameraNext')) && !enabled(e('cameraPrev')) && "+
                        (mode=="empty" ? "/暂无|没有/.test(status) && !status.includes('不支持')" : "status.includes('不支持')"));
                    await writer.CloseDialog(0);
                }
                else
                {
                    await writer.Open(1,first);
                    if (mode == "broken")
                        await writer.Expect("broken","p?.state==='failed' && !rows.length && status.includes('无法读取机位历史')");
                    else await writer.Expect("reopened",Head);
                    await writer.CloseDialog(1);
                    await writer.OtherRecording();
                    await writer.CloseDialog(0);
                }
                writer.Verify(mode != "advance");
            }
        }
    }
}

static class WindowTests
{
    static int result = 1;

    static void Fail(Exception ex)
    {
        result = 1;
        Console.WriteLine("FAIL "+StudioWindow.WindowCase.Stage+" "+ex.GetBaseException().GetType().Name);
    }

    [STAThread]
    public static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.ThreadException += (s,e) => { Fail(e.Exception); Application.ExitThread(); };
        EventHandler start = null;
        start = async delegate {
            Application.Idle -= start;
            try { await StudioWindow.WindowCase.Run(args); result = 0; }
            catch (Exception ex) { Fail(ex); }
            finally { Application.ExitThread(); }
        };
        Application.Idle += start;
        Application.Run();
        if (result == 0) Console.WriteLine("PASS "+args[0]);
        return result;
    }
}
