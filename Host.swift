import Cocoa
import WebKit
class Host: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate {
    var window:NSWindow!
    var view:WKWebView!
    func applicationDidFinishLaunching(_ notification: Notification) {
        let cfg=WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        cfg.userContentController.add(self,name:"bridge")
        view=WKWebView(frame:.zero,configuration:cfg)
        view.navigationDelegate=self
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:1000,height:740),styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        window.title="Самғай"
        window.contentView=view
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        view.loadHTMLString(try! String(contentsOfFile:CommandLine.arguments[1],encoding:.utf8),baseURL:nil)
        DispatchQueue.global().async {
            while let line=readLine() {
                DispatchQueue.main.async { self.view.evaluateJavaScript("receive("+line+")") }
            }
            DispatchQueue.main.async { NSApp.terminate(nil) }
        }
    }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard var data=message.body as? [String:Any] else {return}
        if data["op"] as? String == "import" {
            let panel=NSOpenPanel()
            guard panel.runModal() == .OK else {return}
            data["path"]=panel.url!.path
        }
        if let line=try? JSONSerialization.data(withJSONObject:data) {
            FileHandle.standardOutput.write(line+Data([10]))
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool {true}
}
let app=NSApplication.shared
let host=Host()
app.delegate=host
app.setActivationPolicy(.regular)
app.run()
