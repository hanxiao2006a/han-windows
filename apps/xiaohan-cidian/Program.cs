using System.IO.Compression;
using System.Reflection;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace XiaohanCidian;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        ApplicationConfiguration.Initialize();
        Application.Run(new MainForm());
    }
}

internal sealed class MainForm : Form
{
    // 内嵌网页版本标记：更新内嵌 HTML 时改这里，旧缓存会被刷新
    private const string AppDataVersion = "2026-12-17-v1";

    private readonly WebView2 _webView = new() { Dock = DockStyle.Fill };

    public MainForm()
    {
        Text = "晓寒词典";
        Width = 1280;
        Height = 860;
        MinimumSize = new Size(480, 360);
        StartPosition = FormStartPosition.CenterScreen;
        Controls.Add(_webView);
        Load += OnLoad;
    }

    private async void OnLoad(object? sender, EventArgs e)
    {
        try
        {
            string baseDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "XiaohanCidian");
            string appDir = Path.Combine(baseDir, "app");
            Directory.CreateDirectory(appDir);

            string indexPath = Path.Combine(appDir, "index.html");
            string versionPath = Path.Combine(appDir, "version.txt");
            string? currentVersion = File.Exists(versionPath) ? File.ReadAllText(versionPath).Trim() : null;
            if (currentVersion != AppDataVersion || !File.Exists(indexPath))
            {
                ExtractEmbeddedHtml(indexPath);
                File.WriteAllText(versionPath, AppDataVersion);
            }

            string userDataDir = Path.Combine(baseDir, "WebView2Data");
            var env = await CoreWebView2Environment.CreateAsync(null, userDataDir);
            await _webView.EnsureCoreWebView2Async(env);

            var core = _webView.CoreWebView2;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = true;
            core.Settings.IsZoomControlEnabled = true;
            // 外部链接（发音音频等 https 资源）在应用内正常加载；
            // 新窗口请求改为当前窗口打开，避免弹出空白窗
            core.NewWindowRequested += (_, args) =>
            {
                args.Handled = true;
                core.Navigate(args.Uri);
            };

            _webView.Source = new Uri(indexPath);
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "启动失败：" + ex.Message + "\n\n请确认系统已安装 Microsoft Edge WebView2 运行时（Windows 11 自带）。",
                "晓寒词典", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        }
    }

    private static void ExtractEmbeddedHtml(string indexPath)
    {
        var assembly = Assembly.GetExecutingAssembly();
        string resourceName = assembly.GetManifestResourceNames()
            .First(n => n.EndsWith("index.html.gz", StringComparison.OrdinalIgnoreCase));
        using Stream resource = assembly.GetManifestResourceStream(resourceName)
            ?? throw new InvalidOperationException("内嵌页面资源缺失");
        using var gzip = new GZipStream(resource, CompressionMode.Decompress);
        using var file = File.Create(indexPath);
        gzip.CopyTo(file);
    }
}
