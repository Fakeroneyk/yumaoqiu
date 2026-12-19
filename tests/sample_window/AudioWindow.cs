using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

// Compiled only into the isolated desktop test. Observe the element's native
// track without redirecting playback through a Web Audio resampler.
internal static partial class PlaybackWindow
{
    static Task<Stream> responseBody;

    static async Task Sound(Form writer, string mode)
    {
        Check(mode == "44100" || mode == "48000" || mode == "silent");
        if (mode != "48000") { await SoundClip(writer, mode); return; }
        using (var reader = Create("viewer"))
        {
            view = (WebView2)reader.Controls[0];
            reader.Show();
            await Expect("reader", "e('mode').dataset.access==='read' && enabled('findVideos')");
            await SoundClip(writer, mode);
            reader.Close();
        }
        view = (WebView2)writer.Controls[0];
    }

    static async Task SaveObservation(string name, string expression)
    {
        Check(view.CoreWebView2.IsMuted);
        string sample = await Eval("return " + expression);
        Check(!String.IsNullOrEmpty(sample) && sample != "null");
        using (var file = new FileStream(name + ".json", FileMode.CreateNew, FileAccess.Write))
        using (var writer = new StreamWriter(file)) writer.Write(sample);
    }

    static async Task Monitor(string key, int wait)
    {
        // Keep the independent zero-output monitor running even when the
        // native track sends no packets. Never infer silence from an empty log.
        stage = key;
        var n = await Eval("return q.audio.levels.length");
        await Expect(key, "q.audio.ctx.state==='running' && !q.audio.error && q.audio.levels.length>=" +
            n + "+" + wait, 4500);
        await SaveObservation("levels-" + key, "q.audio.levels.slice(-16)");
    }

    static async Task Track(string key)
    {
        await SaveObservation("count-" + key, "[q.audio.count,q.audio.rows.length]");
        await SaveObservation("track-" + key, @"q.audio.rows.map(r=>
            [...r.slice(0,7),btoa(String.fromCharCode(...new Uint8Array(r[7].buffer)))])");
        Check(await Eval("q.audio.rows=[];return !q.audio.error") == "true");
    }

    static async Task MarkedFrame(string label, int index)
    {
        await Expect(label+"-start","v&&!v.paused&&(q.audio.before=[performance.now(),v.currentTime],true)");
        await Capture(label, 0, index, 0, false);
        await SaveObservation("frame-" + label, "[...q.audio.before,performance.now(),v.currentTime]");
    }

    static async Task SoundClip(Form writer, string mode)
    {
        view.CoreWebView2.IsMuted = true;
        Check(view.CoreWebView2.IsMuted);
        await Observe();
        view.CoreWebView2.WebResourceResponseReceived += (s,e) => {
            if (!e.Request.Uri.StartsWith(Origin+"sample/", StringComparison.Ordinal)) return;
            if (responseBody != null) { failedCode = -2; return; }
            responseBody = e.Response.GetContentAsync();
        };
        await Open("first.mp4");
        await Generate("sampleOpen", 0, 6);
        await Capture("first", 0, 0, 0, true);
        stage = "actual-response";
        Check(responseBody != null && await Task.WhenAny(responseBody, Task.Delay(4000)) == responseBody);
        using (var response = await responseBody)
        using (var file = new FileStream("response.mp4",FileMode.CreateNew,FileAccess.Write))
        {
            Check(response != null);
            await response.CopyToAsync(file);
            Check(file.Length > 0 && file.Length < 1024*1024);
        }
        Check(view.CoreWebView2.IsMuted);
        // This is an element-only stream of a synthetic clip. No external
        // device is opened. The monitor has both zero samples and zero gain.
        string tracks = await Eval(@"const media=v.captureStream();
            const a=q.audio={media,levels:[],rows:[],count:0};
            for(const t of media.getVideoTracks())t.stop();
            return media.getAudioTracks().length");
        if (mode == "silent")
        {
            Check(tracks == "0");
            await Click("samplePlay");
            await Expect("silent-playing","v&&!v.paused&&v.currentTime>1.05");
            await MarkedFrame("playing", 1);
            Check(await Eval("return q.audio.media.getAudioTracks().length") == "0");
            await CloseSample();
            return;
        }

        Check(tracks == "1");
        stage = "attach-track";
        Check(await Eval(@"const a=q.audio;
            const tr=a.media.getAudioTracks()[0];
            const reader=a.reader=new MediaStreamTrackProcessor({track:tr,maxBufferSize:64}).readable.getReader();
            const ctx=a.ctx=new AudioContext({sampleRate:" + mode + @"});
            const node=a.node=ctx.createMediaStreamSource(a.media),
              tap=a.tap=ctx.createScriptProcessor(2048,2,2), sink=a.sink=ctx.createGain();
            sink.gain.value=0;
            tap.onaudioprocess=e=>{
              for(let i=0;i<e.outputBuffer.numberOfChannels;i++)e.outputBuffer.getChannelData(i).fill(0);
              const b=e.inputBuffer;
              if(b.numberOfChannels!==2||sink.gain.value!==0){a.error=true;return}
              const peak=i=>b.getChannelData(i).reduce((p,x)=>Math.max(p,Math.abs(x)),0);
              a.levels.push([a.levels.length,performance.now(),e.playbackTime,b.sampleRate,b.length,peak(0),peak(1)]);
            };
            node.connect(tap);tap.connect(sink);sink.connect(ctx.destination);
            ctx.resume().catch(()=>{a.error=true});
            (async()=>{for(;;){
              const {done,value:f}=await reader.read();
              if(done)return;
              try {
                const n=f.numberOfFrames;
                if(n<128||n>4096||f.numberOfChannels!==2||f.format!=='f32-planar'||a.count>5000)throw Error();
                const pcm=new Float32Array(n*2);
                f.copyTo(pcm,{format:'f32',planeIndex:0});
                const data=Int16Array.from(pcm,x=>{
                  if(!Number.isFinite(x)||Math.abs(x)>1)throw Error();
                  return Math.round(32000*x)
                });
                a.rows.push([a.count++,performance.now(),v.currentTime,f.sampleRate,n,f.numberOfChannels,f.format,data]);
              } finally {f.close()}
            }})().catch(()=>{a.error=true});
            return tr.readyState==='live'") == "true");
        await Monitor("initial", 20);
        Check(await Eval("return q.audio.rows.length") == "0");
        await Click("samplePlay");
        await Expect("playing", "v&&!v.paused&&v.currentTime>1.05");
        await MarkedFrame("playing", 1);
        await Monitor("playing", 17);
        await Click("samplePlay");
        await Capture("paused", 0, 1, 0, true);
        await Monitor("paused", 24);
        await Track("first");
        await Seek(600000);
        await Capture("seek", 0, 3, 0, true);
        await Monitor("held", 22);
        Check(await Eval("return q.audio.rows.length") == "0");
        await Click("samplePlay");
        await Expect("resume", "v&&!v.paused&&v.currentTime>5.23");
        await MarkedFrame("resume", 3);
        await Monitor("resume", 17);
        if (mode == "44100")
        {
            await Expect("tail", "v&&!v.paused&&v.currentTime>6.92");
            await MarkedFrame("tail", 4);
            await Monitor("tail", 18);
            await Expect("continued", "v&&!v.paused&&v.currentTime>7.55&&!v.ended");
            await CloseSample();
        }
        else
        {
            // Revise while the current element is visibly and audibly active.
            await Expect("later", "v&&!v.paused&&v.currentTime>6.35");
            await MarkedFrame("later", 4);
            var reader = view;
            view = (WebView2)writer.Controls[0];
            long change = Clock.ElapsedMilliseconds;
            await SaveLabels();
            view = reader;
            await Expect("stale", "q.state==='failed'&&q.hint==='stale'&&panel.dataset.state==='failed'&&!v", 6000);
            await CheckCleared("revision");
            revisionMs = Clock.ElapsedMilliseconds - change;
        }
        await Monitor("stopped", 25);
        await Track("second");
        Check(await Eval(@"const a=q.audio;
            for (const t of a.media.getTracks())t.stop();
            a.ctx.close();return !a.error&&!v&&q.current.paused&&!q.current.currentSrc") == "true");
        Check(view.CoreWebView2.IsMuted);
    }
}
