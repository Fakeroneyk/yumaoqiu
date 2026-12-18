using System;
using System.Drawing;
using System.Text;
using System.Windows.Forms;

// Host-owned modal confirmation. Its displayed values come from the bound
// request, never from page text, the clipboard or an editable service field.
internal sealed class ApprovalConfirmation : Form
{
    long clicked = -1;

    internal static bool Available(Form owner)
    {
        return owner != null && !owner.IsDisposed && !owner.Disposing && owner.IsHandleCreated &&
               !owner.InvokeRequired && owner.Visible && owner.WindowState != FormWindowState.Minimized;
    }

    internal static long Ask(Form owner, CoachRequest request, Func<bool> current)
    {
        if (!Available(owner) || !owner.Enabled || !current()) return -1;
        using (var prompt = new ApprovalConfirmation(owner, request))
        using (var revoke = new Timer { Interval = 25 })
        {
            revoke.Tick += delegate {
                if (!Available(owner) || !current()) prompt.Close();
            };
            revoke.Start();
            var result = prompt.ShowDialog(owner);
            return result == DialogResult.Yes && Available(owner) && current() ? prompt.clicked : -1;
        }
    }

    static Label Caption(string name, string text)
    {
        return new Label {
            Name = name, Text = text, UseMnemonic = false, AutoSize = true,
            MaximumSize = new Size(530, 0), Margin = new Padding(0, 7, 0, 4)
        };
    }

    static TextBox Value(string name, string label, string text, int lines)
    {
        return new TextBox {
            Name = name, AccessibleName = label, Text = text, ReadOnly = true,
            Multiline = true, WordWrap = true, ScrollBars = ScrollBars.Vertical,
            Dock = DockStyle.Fill, Margin = new Padding(0, 0, 0, 4),
            Size = new Size(530, SystemFonts.MessageBoxFont.Height * lines + 12)
        };
    }

    ApprovalConfirmation(Form owner, CoachRequest request)
    {
        Name = "ApprovalConfirmation";
        Text = "羽迹 · 确认本次发送";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = ShowInTaskbar = false;
        StartPosition = FormStartPosition.CenterParent;
        Opacity = owner.Opacity;
        AutoScaleMode = AutoScaleMode.Font;
        Font = SystemFonts.MessageBoxFont;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        Padding = new Padding(18, 10, 18, 16);
        var body = new TableLayoutPanel {
            AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
            Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 9
        };
        body.Controls.Add(Caption("Purpose", "本次用途　" + request.Purpose), 0, 0);
        body.Controls.Add(Caption("ServiceLabel", "服务地址"), 0, 1);
        body.Controls.Add(Value("Endpoint", "服务地址", request.Endpoint, 3), 0, 2);
        body.Controls.Add(Caption("ModelLabel", "模型"), 0, 3);
        body.Controls.Add(Value("Model", "模型", request.Model, 2), 0, 4);
        body.Controls.Add(Caption("SummaryLabel", "将发送以下内容"), 0, 5);
        var preview = new TabControl {
            Name = "PreviewTabs", Size = new Size(530, SystemFonts.MessageBoxFont.Height * 5 + 48),
            Dock = DockStyle.Fill, Margin = Padding.Empty
        };
        var summary = new TabPage("发送摘要");
        summary.Controls.Add(Value("Summary", "发送摘要", request.Summary, 5));
        var raw = new TabPage("完整请求正文");
        string json = new UTF8Encoding(false, true).GetString(request.CopyBody());
        raw.Controls.Add(Value("Body", "完整请求正文", json, 5));
        preview.TabPages.Add(summary);
        preview.TabPages.Add(raw);
        body.Controls.Add(preview, 0, 6);
        body.Controls.Add(Caption("Risk",
            "服务商可能收费。仅授权本次发送，确认后 5 分钟内有效。\r\n" +
            "取消会停止后续发送，已经发出的内容无法保证撤回。"), 0, 7);

        var buttons = new FlowLayoutPanel {
            AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Anchor = AnchorStyles.Right,
            Margin = new Padding(0, 9, 0, 0), WrapContents = false
        };
        var cancel = new Button {
            Name = "CancelSend", Text = "取消", DialogResult = DialogResult.Cancel,
            Padding = new Padding(8, 4, 8, 4), AutoSize = true, TabIndex = 0
        };
        var allow = new Button {
            Name = "AllowOnce", Text = "仅允许本次发送", DialogResult = DialogResult.Yes,
            Padding = new Padding(8, 4, 8, 4), AutoSize = true, TabIndex = 1
        };
        allow.Click += delegate { clicked = ApprovalTime.Now; };
        buttons.Controls.Add(cancel);
        buttons.Controls.Add(allow);
        body.Controls.Add(buttons, 0, 8);
        Controls.Add(body);
        AcceptButton = CancelButton = cancel;
        Shown += delegate { cancel.Focus(); };
    }
}
