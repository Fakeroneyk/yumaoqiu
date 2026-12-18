using System;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// A native modal with no shell namespace, Recent Documents or network provider.
internal sealed class NativePicker : Form
{
    readonly TextBox pathBox = new TextBox { Name = "pathBox", AccessibleName = "本机位置",
        Dock = DockStyle.Fill, MaxLength = 32767, AutoCompleteMode = AutoCompleteMode.None };
    readonly ListView entries = new ListView { Name = "entries", AccessibleName = "文件夹与录像",
        View = View.Details, FullRowSelect = true, HideSelection = false,
        MultiSelect = false, Dock = DockStyle.Fill, HeaderStyle = ColumnHeaderStyle.Nonclickable };
    readonly Label notice = new Label { Name = "notice", AutoEllipsis = true, Dock = DockStyle.Fill,
        TextAlign = ContentAlignment.MiddleLeft };
    readonly Button up = ActionButton("up", "上一级(&U)");
    readonly Button go = ActionButton("go", "前往(&G)");
    readonly Button open = ActionButton("open", "打开(&O)");
    readonly Button cancel = ActionButton("cancel", "取消");
    readonly CancellationTokenSource closing = new CancellationTokenSource();
    string location = "", selected;
    bool loading;

    static Button ActionButton(string name, string text)
    {
        return new Button { Name = name, Text = text, Dock = DockStyle.Fill, MinimumSize = new Size(88, 30) };
    }

    internal static string Choose(Form owner)
    {
        using (var picker = new NativePicker())
            return picker.ShowDialog(owner) == DialogResult.OK ? picker.selected : null;
    }

    NativePicker()
    {
        Text = "选择本机录像";
        StartPosition = FormStartPosition.CenterParent;
        MinimumSize = new Size(510, 360);
        ClientSize = new Size(760, 490);
        ShowInTaskbar = MinimizeBox = false;
        Font = SystemFonts.MessageBoxFont;
        AutoScaleMode = AutoScaleMode.Font;
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(14),
            ColumnCount = 3, RowCount = 5 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 102));
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 102));
        foreach (int height in new[] { 28, 40, 0, 42, 40 })
            layout.RowStyles.Add(height == 0 ? new RowStyle(SizeType.Percent, 100)
                                            : new RowStyle(SizeType.Absolute, height));
        var label = new Label { Text = "本机位置    可粘贴文件夹或 MP4、MOV 录像的完整路径",
                                Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft };
        layout.Controls.Add(label, 0, 0);
        layout.Controls.Add(pathBox, 0, 1);
        layout.Controls.Add(go, 1, 1);
        layout.Controls.Add(up, 2, 1);
        layout.Controls.Add(entries, 0, 2);
        layout.Controls.Add(notice, 0, 3);
        layout.Controls.Add(open, 1, 4);
        layout.Controls.Add(cancel, 2, 4);
        foreach (Control row in new Control[] { label, entries, notice }) layout.SetColumnSpan(row, 3);
        Controls.Add(layout);
        entries.Columns.Add("名称", 480);
        entries.Columns.Add("类型", 100);
        entries.Resize += delegate { entries.Columns[0].Width = Math.Max(160, entries.ClientSize.Width - 130); };
        pathBox.Margin = new Padding(3, 8, 3, 3);
        cancel.DialogResult = DialogResult.Cancel;
        CancelButton = cancel;
        Shown += delegate { LoadPath(""); };
        FormClosing += delegate { closing.Cancel(); };
        go.Click += delegate { LoadPath(pathBox.Text); };
        up.Click += delegate { ParentFolder(); };
        open.Click += delegate { OpenEntry(); };
        entries.ItemActivate += delegate { OpenEntry(); };
        entries.SelectedIndexChanged += delegate { UpdateSelection(); };
        pathBox.TextChanged += delegate { UpdateSelection(); };
        pathBox.KeyDown += delegate(object sender, KeyEventArgs e) {
            if (e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; LoadPath(pathBox.Text); }
        };
        entries.KeyDown += delegate(object sender, KeyEventArgs e) {
            if (e.KeyCode == Keys.Back) { e.SuppressKeyPress = true; ParentFolder(); }
        };
    }

    void UpdateSelection()
    {
        // An edited or rejected location must never authorize a stale row.
        if (loading) return;
        entries.Enabled = pathBox.Text == location;
        open.Enabled = entries.Enabled && entries.SelectedItems.Count == 1;
    }

    void ParentFolder()
    {
        if (location.Length == 0) return;
        LoadPath(location.Length == 3 ? "" : location.Substring(0, Math.Max(3, location.LastIndexOf('\\'))));
    }

    void OpenEntry()
    {
        if (!loading && pathBox.Text == location && entries.SelectedItems.Count == 1)
            LoadPath(PickerFiles.Child(location, entries.SelectedItems[0].Text));
    }

    async void LoadPath(string path)
    {
        if (loading || closing.IsCancellationRequested) return;
        var stop = closing.Token;
        loading = true;
        entries.Enabled = go.Enabled = up.Enabled = open.Enabled = pathBox.Enabled = false;
        notice.ForeColor = SystemColors.ControlText;
        notice.Text = "正在读取本机位置…";
        try
        {
            PickerFiles page = await Task.Run(() => PickerFiles.Read(path, stop));
            if (stop.IsCancellationRequested) return;
            if (page.File)
            {
                selected = page.Location;
                DialogResult = DialogResult.OK;
                return;
            }
            entries.BeginUpdate();
            try
            {
                entries.Items.Clear();
                location = pathBox.Text = page.Location;
                foreach (var entry in page.Entries)
                {
                    string type = location == "" ? "本机磁盘" : entry.Folder ? "文件夹" : "录像";
                    entries.Items.Add(new ListViewItem(new[] { entry.Name, type }));
                }
            }
            finally { entries.EndUpdate(); }
            notice.Text = page.Limited ? "仅列出前 5,000 项。可粘贴完整路径直接打开。" :
                page.Entries.Count == 0 ? "此位置没有可选项目。请返回上一级或输入其他位置。" :
                "选择一段 MP4 或 MOV 录像。打开后可确认保管方式。";
            if (entries.Items.Count != 0) entries.Items[0].Focused = entries.Items[0].Selected = true;
        }
        catch (OperationCanceledException) { return; }
        catch (Exception ex)
        {
            if (stop.IsCancellationRequested) return;
            if (!(ex is IOException || ex is InvalidDataException || ex is UnauthorizedAccessException))
                notice.Text = "无法读取此位置。请检查本机磁盘后重试。";
            else
                notice.Text = "请检查路径及权限，选择本机固定磁盘上的普通文件夹或 MP4、MOV 录像。";
            notice.ForeColor = SystemColors.HotTrack;
            pathBox.Text = path;
        }
        finally
        {
            if (!stop.IsCancellationRequested && selected == null)
            {
                loading = false;
                go.Enabled = pathBox.Enabled = true;
                up.Enabled = location.Length > 0;
                UpdateSelection();
                if (pathBox.Text != location || entries.Items.Count == 0) pathBox.Focus();
                else entries.Focus();
            }
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) closing.Dispose();
        base.Dispose(disposing);
    }
}
