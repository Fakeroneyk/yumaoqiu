// Only compiled into the local quality harness. Drive the existing packaged
// WebView and native exit prompt without sending global keyboard or mouse input.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static partial class PlaybackWindow
{
    static readonly List<string> QualityChecks = new List<string>();
    const string Dirty = "document.documentElement.dataset.qualityDirty==='true'";
    const string Clean = "document.documentElement.dataset.qualityDirty==='false'";
    const string Choices = @"[...e('qualityBody').querySelectorAll('input[type=radio]:checked')]
        .map(r=>r.value).join(',')";
    const string Stamp = @"[...e('qualityBody').querySelectorAll('[data-result]')]
        .map(r=>r.textContent).join(',')";

    static readonly List<int[]> CourtErrors = new List<int[]>();

    static void CheckCourt(Bitmap image, int[] bounds, int[] reference)
    {
        Check(reference.Length == 51);
        double scale = Math.Min(bounds[4] / 320.0, bounds[5] / 180.0);
        double left = bounds[2] + (bounds[4] - 320 * scale) / 2;
        double top = bounds[3] + (bounds[5] - 180 * scale) / 2;
        var errors = new int[7];
        for (int i = 0; i < errors.Length; ++i)
        {
            int k = 16 + i*5;
            int x = (int)((left + (reference[k]+0.5)*scale)*image.Width/bounds[0]);
            int y = (int)((top + (reference[k+1]+0.5)*scale)*image.Height/bounds[1]);
            Color c = image.GetPixel(x, y);
            Check(c.A == 255);
            errors[i] = Math.Max(Math.Abs(c.R-reference[k+2]),
                Math.Max(Math.Abs(c.G-reference[k+3]), Math.Abs(c.B-reference[k+4])));
            if (errors[i] > 42) Console.Error.WriteLine("chart " + i + " delta " + errors[i]);
            Check(errors[i] <= 42);
        }
        CourtErrors.Add(errors);
    }

    static async Task QualityCheck(string name, string test)
    {
        Check(view.CoreWebView2.IsMuted);
        await Expect(name, test);
        QualityChecks.Add(name);
    }

    static Task SelectRating(string key, string value)
    {
        return Expect("select-" + key, "(()=>{const r=document.querySelector(" +
            "'input[name=quality-" + key + "][value=" + value + "]');" +
            "if(!r || r.disabled || !r.getClientRects().length)return false;r.click();return r.checked})()");
    }

    static async Task Motion(int clip)
    {
        await Expect("foreground", "document.hasFocus() && !document.hidden && !v.seeking" +
            " && (v.scrollIntoView({block:'center'}),true)");
        await Click("samplePlay");
        await Expect("motion", "v&&!v.paused&&v.currentTime>1.08");
        await Capture(clip == 0 ? "playing" : "moving", clip, 1, 0, false);
        await Click("samplePlay");
        await Expect("paused", "v.paused && !v.seeking && p.textContent==='72000'");
        await Click("qualityOpen");
        await Expect("eligible", "enabled('qualityMotion') && !e('qualityMotion').checked");
        await Click("qualityMotion");
    }

    static async Task DrivePrompt(Form host, bool keep)
    {
        var timer = Stopwatch.StartNew();
        while (timer.ElapsedMilliseconds < 6500)
        {
            await Task.Delay(25);
            var prompt = Application.OpenForms.Cast<Form>().SingleOrDefault(f => f.Name == "QualityExitConfirmation");
            if (prompt == null || !prompt.Visible) continue;
            try
            {
                var stay = (Button)prompt.Controls.Find("KeepQualityDrafts", true).Single();
                var drop = (Button)prompt.Controls.Find("DiscardQualityDrafts", true).Single();
                var layout = prompt.Controls.OfType<TableLayoutPanel>().Single();
                var label = layout.Controls.OfType<Label>().Single();
                bool valid = prompt.Owner == host && prompt.AcceptButton == stay && prompt.CancelButton == stay &&
                    label.Text.Contains("有尚未保存的拍摄核对") && !view.Enabled;
                (keep ? stay : drop).PerformClick();
                Check(valid);
            }
            catch
            {
                if (!prompt.IsDisposed && prompt.Visible) prompt.DialogResult = DialogResult.Cancel;
                throw;
            }
            return;
        }
        throw new TimeoutException();
    }

    static async Task Quality(Form studio)
    {
        view.CoreWebView2.IsMuted = true;
        Check(view.CoreWebView2.IsMuted);
        await Observe();
        await Open("first.mp4");
        await Generate("sampleOpen", 0, 6);
        await Capture("first", 0, 0, 0, true);
        await Click("qualityOpen");
        await QualityCheck("empty", Clean + " && " + Choices + "==='unknown,unknown,unknown,unknown' && " +
            "e('qualityMotion').disabled && e('qualityConfirm').disabled && " +
            "e('qualityInterval').textContent===e('sampleInterval').textContent");
        await Click("qualityReturn");
        await Motion(0);
        foreach (var key in new[] { "court", "feet", "far", "shake" }) await SelectRating(key, "good");
        await Click("qualityConfirm");
        await QualityCheck("four", Dirty + " && " + Stamp + "==='已核对,已核对,已核对,已核对'" +
            " && e('qualityStatus').textContent.includes('未保存')");
        await SelectRating("feet", "adjust");
        await Expect("one-change", Stamp + "==='已核对,待确认,已核对,已核对' && " +
            "e('qualityAdvice').textContent.includes('重拍')");
        await Expect("undo-feet", "(document.querySelector('[data-quality=feet] [data-undo]').click(),true)");
        await QualityCheck("undo", Choices + "==='good,good,good,good' && " +
            Stamp + "==='已核对,已核对,已核对,已核对'");
        await Expect("focus-back", "(e('sourceBack').focus(),document.activeElement===e('sourceBack'))");
        await Click("sourceBack");
        await Click("qualityStay");
        await QualityCheck("cancel-leave", Dirty + " && !e('qualityLeave').open && v && " +
            "e('sourceDialog').open && document.activeElement.id==='sourceBack'");
        await Click("qualityReturn");
        await Seek(840000);
        await Capture("switch", 0, 4, 0, true);
        await Seek(1128000);
        await Capture("vacant", 0, 5, 0, true);
        await Expect("no-automatic-change", Choices + "==='good,good,good,good'");
        await CloseSample();
        await Click("sourceBack");
        await Click("qualityKeep");
        await QualityCheck("retain", Dirty + " && !e('sourceDialog').open && enabled('qualityHint')");
        await Open("first.mp4");
        await Expect("shortcut", "e('qualitySaved').querySelectorAll('button').length===1");
        await Generate("sampleOpen", 0, 6);
        await Capture("again", 0, 0, 0, true);
        await Click("qualityOpen");
        await Expect("pending-restore", "enabled('qualityRestore') && e('qualityConfirm').disabled");
        await Click("qualityRestore");
        await QualityCheck("same-clip", Choices + "==='good,good,good,unknown' && " + Stamp +
            "==='待确认,待确认,待确认,待核' && e('qualityMotion').disabled");
        await Click("qualityDiscard");
        await Click("qualityDrop");
        await QualityCheck("discard", Clean + " && " + Choices + "==='unknown,unknown,unknown,unknown'");
        await Click("qualityReturn");
        await CloseSample();
        await Click("sourceBack");

        await Open("second.mp4");
        await Generate("sampleEnd", 7, 1);
        await Capture("single", 1, 7, 7, true);
        await Click("samplePlay");
        await Expect("held", "v.ended && v.paused");
        await Click("qualityOpen");
        await QualityCheck("held-tail", Clean + " && e('qualityMotion').disabled && e('qualityConfirm').disabled");
        await Click("qualityReturn");
        await CloseSample();
        await Generate("sampleOpen", 0, 6);
        await Capture("cropped", 1, 0, 0, true);
        await Motion(1);
        foreach (var key in new[] { "court", "feet", "far", "shake" }) await SelectRating(key, "adjust");
        await Click("qualityConfirm");
        await QualityCheck("second-clip", Dirty + " && " + Choices + "==='adjust,adjust,adjust,adjust' && " +
            "e('qualitySummary').textContent.includes('有抖动') && e('qualityAdvice').textContent.includes('调整')");
        await Click("qualityReturn");
        await Seek(840000);
        await Capture("glare", 1, 4, 0, true);
        await CloseSample();
        await Click("sourceBack");
        await Click("qualityDrop");
        await Expect("clean-writer", Clean + " && !e('sourceDialog').open && enabled('findVideos')");

        using (var reader = Create("viewer"))
        {
            view = (WebView2)reader.Controls[0];
            reader.Show();
            await Expect("viewer", "e('mode').dataset.access==='read' && enabled('findVideos')");
            view.CoreWebView2.IsMuted = true;
            await Observe();
            await Open("first.mp4");
            await Generate("sampleOpen", 0, 6);
            await Capture("reader", 0, 0, 0, true);
            await Click("qualityOpen");
            await SelectRating("court", "good");
            await Click("qualityConfirm");
            await QualityCheck("read-only", Dirty + " && e('qualityStatus').textContent.includes('只读')");
            await Click("qualityReturn");
            view = (WebView2)studio.Controls[0];
            long change = Clock.ElapsedMilliseconds;
            await SaveLabels();
            view = (WebView2)reader.Controls[0];
            await Expect("stale", "q.state==='failed' && q.hint==='stale' && panel.dataset.state==='failed'" +
                " && enabled('sourceBack') && !v", 6000);
            await CheckCleared("revision");
            revisionMs = Clock.ElapsedMilliseconds - change;
            await Click("qualityOpen");
            await QualityCheck("invalidated", Dirty + " && !v && e('qualityConfirm').disabled && " +
                "e('qualityReturn').disabled && " + Choices + "==='good,unknown,unknown,unknown'");
            await Click("sourceBack");
            await Click("qualityKeep");
            await Click("refresh");
            await Expect("fresh", "enabled('findVideos') && e('mode').dataset.access==='read'");
            await Open("first.mp4");
            await Generate("sampleOpen", 0, 6);
            await Capture("renewed", 0, 0, 0, true);
            await Click("qualityOpen");
            await Click("qualityRestore");
            await QualityCheck("new-revision", Dirty + " && " + Stamp + "==='待确认,待核,待核,待核'");
            stage = "prompt-cancel";
            var privacy = window.GetField("privacy", Private).GetValue(reader);
            Check(privacy != null);
            var ask = DrivePrompt(reader, true);
            reader.Close();
            reader.Close();
            await ask;
            await Task.Delay(80);
            Check(!reader.IsDisposed && reader.Visible && view.Enabled);
            await SelectRating("far", "adjust");
            await QualityCheck("native-cancel", Dirty + " && " + Choices + "==='good,unknown,adjust,unknown'" +
                " && enabled('qualityConfirm') && v && !v.error");
            Check(ReferenceEquals(privacy, window.GetField("privacy", Private).GetValue(reader)));
            await Click("qualityReturn");
            await Seek(600000);
            await Capture("after-cancel", 0, 3, 0, true);
            await CloseSample();
            await Click("sourceBack");
            await Click("qualityKeep");
            await Click("privacyMenu");
            await Expect("privacy-restored", "e('privacyDialog').open && enabled('privacyClose')");
            await Click("privacyClose");
            await QualityCheck("privacy", Dirty + " && !e('privacyDialog').open && enabled('privacyMenu')");
            stage = "prompt-discard";
            ask = DrivePrompt(reader, false);
            reader.Close();
            await ask;
            var timer = Stopwatch.StartNew();
            while (!reader.IsDisposed && timer.ElapsedMilliseconds < 3000) await Task.Delay(20);
            Check(reader.IsDisposed);
            QualityChecks.Add("native-discard");
        }
        view = (WebView2)studio.Controls[0];
        await Expect("writer-still-active", Clean + " && enabled('findVideos')");
    }
}
