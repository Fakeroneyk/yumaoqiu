using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Text;
using System.Windows.Forms;

// All wording and choices are derived from the host's frozen comparison or
// the verified original request and refreshed clip history. No page text.
internal sealed class QualityDialogText
{
    internal readonly string Title, Details, Cancel, Confirm;
    internal readonly bool CanDiscard;
    static readonly string[] Fields = { "全场", "脚底", "远端球员", "抖动" };

    static string N(long value) { return value.ToString(CultureInfo.InvariantCulture); }

    static string Clock(long ticks)
    {
        // The original timeline is 60,000 Hz. Keep the full integers below
        // even if two different boundaries fall within the same millisecond.
        long ms = ticks / 60;
        return String.Format(CultureInfo.InvariantCulture, "{0:00}:{1:00}:{2:00}.{3:000}",
            ms / 3600000, ms / 60000 % 60, ms / 1000 % 60, ms % 1000);
    }

    static void Describe(StringBuilder body, string fingerprint, HistoryClip clip)
    {
        body.AppendLine("录像指纹　" + fingerprint.Substring(0, 12) + "…" + fingerprint.Substring(56));
        body.AppendLine("原片　" + Clock(clip.StartTicks) + " – " + Clock(clip.StopTicks) +
            "（不含终点）　" + N(clip.Frames) + " 帧");
        body.AppendLine("主流 " + N(clip.Stream) + "　刻度 " + N(clip.StartTicks) + " – " +
            N(clip.StopTicks) + "　首帧 PTS " + N(clip.FirstPts));
    }

    static string Answer(int index, string value)
    {
        switch (value)
        {
            case "good": return index == 3 ? "稳定" : "看得清";
            case "adjust": return index == 3 ? "有抖动" : "需要调整";
            case "unknown": return "待核";
            default: throw new InvalidDataException();
        }
    }

    static string Origin(long version)
    {
        return version == 0 ? "" : "（来源修订 " + N(version) + "）";
    }

    static string Present(long version)
    {
        return version == 0 ? "本段尚无前版" : "本段现版　修订 " + N(version);
    }

    internal QualityDialogText(QualityComparison comparison, string name)
    {
        if (String.IsNullOrEmpty(name) || name.Length > 255 || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
            throw new InvalidDataException();
        bool restore = comparison.Restore != 0;
        Title = restore ? "核对要恢复的版本" : "查看保存内容";
        Cancel = restore ? "返回历史" : "返回修改";
        var body = new StringBuilder();
        // A filename may contain Unicode paragraph separators. Backslashes
        // cannot occur in the original basename, so escaping is unambiguous.
        body.AppendLine("录像　" + name.Replace("\u0085", @"\u0085")
            .Replace("\u2028", @"\u2028").Replace("\u2029", @"\u2029"));
        Describe(body, comparison.Write.Fingerprint, comparison.Write.Clip);
        body.AppendLine(Present(comparison.Version) +
            (restore ? "　恢复目标　修订 " + N(comparison.Restore) : ""));
        body.AppendLine().AppendLine(restore ? "现版 → 目标版　·　本次操作" : "原判断 → 保存后　·　本次操作");

        string[] before = comparison.Before, after = comparison.After, choices = comparison.Choices;
        long[] sources = comparison.Origins, target = comparison.RestoredOrigins;
        for (int i = 0; i < Fields.Length; i++)
        {
            bool same = before[i] == after[i];
            string start = comparison.Version == 0 ? "无记录" : Answer(i, before[i]) + Origin(sources[i]);
            string action, end = Answer(i, after[i]);
            if (restore)
            {
                action = same ? "恢复（判断相同）" : "恢复";
                end += Origin(target[i]);
            }
            else if (choices[i] == "keep")
            {
                action = comparison.Version == 0 ? "未改" : "沿用";
                end += Origin(sources[i]);
            }
            else if (choices[i] == "unknown") action = same ? "主动撤回（原为待核）" : "主动撤回";
            else
            {
                action = same ? "重新确认" : before[i] == "unknown" ? "新增" : "调整";
                end += "（本次确认）";
            }
            body.AppendLine(Fields[i] + "　" + start + " → " + end + "　·　" + action);
        }
        body.AppendLine();
        if (comparison.Changed)
        {
            Confirm = restore ? "确认恢复为新版" : "确认保存新版";
            body.AppendLine("确认后将追加一版，原片和已有记录保持不变。");
        }
        else body.AppendLine("四项判断无变化，不追加新版。");
        body.Append(restore ? "恢复不会改动本窗口的草稿。" : "返回修改会保留草稿，请重新打开样片核对。");
        Details = body.ToString();
    }

    internal QualityDialogText(QualityOutcome outcome, long currentVersion, bool readOnly)
    {
        bool saved = outcome.State == "saved", restore = outcome.Restore != 0;
        if ((!saved && outcome.State != "absent") || currentVersion < outcome.Version ||
            currentVersion == 1 || currentVersion >= 1000000000000L ||
            (saved && (outcome.Revision <= outcome.Version || currentVersion < outcome.Revision)))
            throw new InvalidDataException();
        Title = "拍摄核对查证结果";
        Cancel = readOnly ? "关闭" : "保留待查";
        var body = new StringBuilder();
        if (saved) body.AppendLine("原操作已保存　修订 " + N(outcome.Revision));
        else body.AppendLine(readOnly ? "当前未查到原操作的保存记录。" : "原操作尚未发布。");
        body.AppendLine("刷新后　" + Present(currentVersion));
        Describe(body, outcome.Fingerprint, outcome.Clip);
        body.AppendLine().AppendLine(restore ? "恢复目标　修订 " + N(outcome.Restore) : "原选择");
        var choices = outcome.Choices;
        for (int i = 0; i < Fields.Length; i++)
        {
            string value = choices[i];
            string label = value == "keep" ?
                (outcome.Version == 0 ? "未改，待核" : "沿用修订 " + N(outcome.Version) + " 的判断") :
                !restore && value == "unknown" ? "主动撤回，改为待核" : Answer(i, value);
            body.AppendLine(Fields[i] + "　" + label);
        }
        body.AppendLine();
        if (readOnly) body.Append("此窗口只读。请回到可写窗口查证并处理待查记录。");
        else if (saved)
        {
            Confirm = "确认完成";
            body.Append("确认完成后清除本次待查记录，不会再次提交。");
        }
        else
        {
            CanDiscard = true;
            Confirm = restore ? "取回恢复目标" : "取回原选择";
            body.AppendLine(restore ? "取回后需要重新对照，确认后才能恢复。" : "取回后需要重新打开样片核对。");
            body.Append("放弃后无法再从待查记录中取回。已有历史和本窗口的草稿都会保留。");
        }
        Details = body.ToString();
    }
}

// An activation must begin and end on the same focused control. A lone
// key-up, auto-repeat from a previous window or PerformClick cannot approve.
internal sealed class QualityGesture
{
    Keys pressed;
    internal void Reset() { pressed = Keys.None; }

    internal void Press(Keys key, bool active, bool repeat)
    {
        pressed = active && !repeat && (key == Keys.LButton || key == Keys.Enter || key == Keys.Space)
            ? key : Keys.None;
    }

    internal bool Release(Keys key, bool active)
    {
        bool accept = active && pressed != Keys.None && pressed == key;
        Reset();
        return accept;
    }
}

internal sealed class QualityDialog : Form
{
    readonly Stopwatch shown = new Stopwatch();
    DialogResult approved;

    sealed class DecisionButton : Button
    {
        readonly QualityGesture gesture = new QualityGesture();
        readonly QualityDialog dialog;
        readonly DialogResult result;

        internal DecisionButton(QualityDialog dialog, DialogResult result)
        {
            this.dialog = dialog;
            this.result = result;
        }

        bool Active()
        {
            return dialog.shown.IsRunning && dialog.Modal && ActiveForm == dialog &&
                dialog.DialogResult == DialogResult.None && Focused && Enabled && Visible && ModifierKeys == Keys.None;
        }

        protected override void OnLostFocus(EventArgs e)
        {
            gesture.Reset();
            base.OnLostFocus(e);
        }

        protected override void OnClick(EventArgs e)
        {
            // Button.OnClick copies the button's DialogResult (None) to the
            // Form. A queued click must not undo a host-side cancellation.
            if (dialog.DialogResult == DialogResult.None) base.OnClick(e);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            // Suppress a second click carried over from the opener.
            gesture.Press(Keys.LButton, Active() && e.Button == MouseButtons.Left &&
                dialog.shown.ElapsedMilliseconds > SystemInformation.DoubleClickTime, e.Clicks != 1);
        }

        protected override void OnMouseClick(MouseEventArgs e)
        {
            base.OnMouseClick(e);
            if (gesture.Release(Keys.LButton, Active() && e.Button == MouseButtons.Left &&
                ClientRectangle.Contains(e.Location))) dialog.Decide(result);
        }

        protected override bool IsInputKey(Keys keyData)
        {
            return keyData == Keys.Enter || keyData == Keys.Space || base.IsInputKey(keyData);
        }

        protected override void WndProc(ref Message m)
        {
            const int KeyDown = 0x100, KeyUp = 0x101;
            if (m.Msg == KeyDown || m.Msg == KeyUp)
            {
                Keys key = (Keys)m.WParam.ToInt32();
                if (key == Keys.Enter || key == Keys.Space)
                {
                    if (m.Msg == KeyDown)
                        gesture.Press(key, Active(), (m.LParam.ToInt64() & 0x40000000L) != 0);
                    else if (gesture.Release(key, Active())) dialog.Decide(result);
                    return;
                }
                gesture.Reset();
            }
            base.WndProc(ref m);
        }
    }

    void Decide(DialogResult result)
    {
        if (approved == DialogResult.None && DialogResult == DialogResult.None)
            DialogResult = approved = result;
    }

    protected override void OnLoad(EventArgs e)
    {
        var area = Screen.FromControl(Owner ?? this).WorkingArea;
        if (Width > area.Width || Height > area.Height)
        {
            Size = new Size(Math.Min(Width, area.Width), Math.Min(Height, area.Height));
            CenterToParent();
        }
        base.OnLoad(e);
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        base.OnFormClosing(e);
        if (e.Cancel || DialogResult != approved) DialogResult = DialogResult.Cancel;
        approved = DialogResult.None;
    }

    internal QualityDialog(QualityComparison comparison, string name)
        : this(new QualityDialogText(comparison, name)) { }

    internal QualityDialog(QualityOutcome outcome, long currentVersion, bool readOnly)
        : this(new QualityDialogText(outcome, currentVersion, readOnly)) { }

    QualityDialog(QualityDialogText message)
    {
        Name = "QualityDialog";
        Text = "羽迹 · " + message.Title;
        StartPosition = FormStartPosition.CenterParent;
        ShowInTaskbar = MinimizeBox = false;
        AutoScaleMode = AutoScaleMode.Font;
        Font = SystemFonts.MessageBoxFont;
        Padding = new Padding(12);
        MinimumSize = new Size(360, 380);
        ClientSize = new Size(Math.Max(610, Font.Height * 36), Math.Max(390, Font.Height * 23));
        var details = new TextBox {
            Name = "QualityDetails", AccessibleName = message.Title, Text = message.Details,
            ReadOnly = true, Multiline = true, WordWrap = true, ScrollBars = ScrollBars.Vertical,
            Dock = DockStyle.Fill, TabIndex = 1, BackColor = SystemColors.Window
        };
        var buttons = new FlowLayoutPanel {
            Dock = DockStyle.Bottom, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
            WrapContents = true, TabIndex = 0, Padding = new Padding(0, 8, 0, 0)
        };
        var cancel = new Button {
            Name = "QualityCancel", Text = message.Cancel, DialogResult = DialogResult.Cancel, TabIndex = 0
        };
        buttons.Controls.Add(cancel);
        if (message.Confirm != null)
            buttons.Controls.Add(new DecisionButton(this, DialogResult.Yes) {
                Name = "QualityConfirm", Text = message.Confirm, TabIndex = 1
            });
        if (message.CanDiscard)
        {
            var allow = new CheckBox { Name = "QualityAllowDiscard", Text = "允许放弃", TabIndex = 2 };
            var discard = new DecisionButton(this, DialogResult.No) {
                Name = "QualityDiscard", Text = "放弃原选择", TabIndex = 3, Enabled = false
            };
            allow.CheckedChanged += delegate { discard.Enabled = allow.Checked; };
            buttons.Controls.Add(allow);
            buttons.Controls.Add(discard);
        }
        foreach (Control control in buttons.Controls)
        {
            control.AutoSize = true;
            control.Padding = new Padding(6, 4, 6, 4);
            control.Anchor = AnchorStyles.Left;
        }
        Controls.Add(details);
        Controls.Add(buttons);
        AcceptButton = CancelButton = cancel;
        ActiveControl = cancel;
        Shown += delegate { cancel.Focus(); shown.Start(); };
    }
}
