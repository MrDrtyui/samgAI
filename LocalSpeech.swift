import Foundation
import AVFoundation
import Speech

// Весь обмен с контроллером через анонимные каналы, звук остаётся в памяти.
func send(_ value: String) {
    FileHandle.standardOutput.write(Data((value+"\n").utf8))
}
func fail(_ reason: String) -> Never {
    send("!"+reason)
    exit(1)
}
final class Capture {
    let engine = AVAudioEngine()
    let recognizer = SFSpeechRecognizer(locale: Locale(identifier:"ru-RU"))
    let request = SFSpeechAudioBufferRecognitionRequest()
    var task: SFSpeechRecognitionTask?
    var first = Date()
    var last: Date?
    var ended: Date?
    var finalText: String?
    var valid = 0
    var peak: Float = 0
    var low: Float = 1
    var timer: Timer?
    var player: AVAudioPlayer?
    var recording = false
    func tone(_ hz: Double) {
        var data=Data()
        func str(_ s:String){data.append(Data(s.utf8))}
        func word(_ n:Int){data.append(UInt8(n & 255));data.append(UInt8((n>>8)&255))}
        func dword(_ n:Int){word(n);word(n>>16)}
        str("RIFF");dword(6436);str("WAVEfmt ");dword(16);word(1);word(1)
        dword(16000);dword(32000);word(2);word(16);str("data");dword(6400)
        for i in 0..<3200 {
            let t=Double(i)/16000
            word(Int(5400*sin(2*Double.pi*hz*t)*sin(Double.pi*5*t)))
        }
        player=try? AVAudioPlayer(data:data)
        guard player?.play()==true else {fail("output")}
        Thread.sleep(forTimeInterval:0.38)
        player?.stop()
    }
    func begin(){
        guard let r=recognizer, r.supportsOnDeviceRecognition, r.isAvailable else { fail("model") }
        request.requiresOnDeviceRecognition=true
        request.shouldReportPartialResults=false
        task=r.recognitionTask(with:request){ result,error in
            if let result=result, result.isFinal { self.finalText=result.bestTranscription.formattedString }
            if error != nil && self.finalText == nil { self.finalText="" }
        }
        let node=engine.inputNode
        let format=node.outputFormat(forBus:0)
        guard format.sampleRate>0 && format.channelCount>0 else {fail("input")}
        tone(880)
        node.installTap(onBus:0,bufferSize:1024,format:format){buffer,_ in
            guard let values=buffer.floatChannelData?[0],buffer.frameLength>0 else {return}
            var power:Float=0
            for i in 0..<Int(buffer.frameLength){power+=values[i]*values[i]}
            let rms=sqrt(power/Float(buffer.frameLength))
            self.request.append(buffer)
            DispatchQueue.main.async {
                self.low=min(self.low,rms)
                self.peak=max(self.peak,rms)
                if rms>0.009 {self.last=Date();self.valid+=1}
            }
        }
        do {try engine.start()} catch {fail("input")}
        first=Date()
        recording=true
        send("listening")
        timer=Timer.scheduledTimer(withTimeInterval:0.05,repeats:true){_ in self.check()}
    }
    func finish(){
        if !recording {return}
        recording=false
        engine.stop()
        engine.inputNode.removeTap(onBus:0)
        request.endAudio()
        ended=Date()
        tone(440)
        send("processing")
    }
    func check(){
        if let end=ended {
            if let text=finalText {
                if valid<4 || peak<max(0.012,low*1.6) {send("text ")}
                else {send("text "+text.replacingOccurrences(of:"\n",with:" "))}
                exit(0)
            }
            if Date().timeIntervalSince(end)>8 {fail("model")}
        } else if !engine.isRunning {fail("input")}
        else if Date().timeIntervalSince(first)>20 || Date().timeIntervalSince(last ?? first)>(last==nil ? 6 : 1.5) {finish()}
    }
}
let capture=Capture()
guard capture.recognizer?.supportsOnDeviceRecognition==true else {fail("model")}
SFSpeechRecognizer.requestAuthorization { auth in
    guard auth == .authorized else {fail("permission")}
    AVCaptureDevice.requestAccess(for:.audio){ ok in
        guard ok else {fail("permission")}
        DispatchQueue.main.async {capture.begin()}
    }
}
DispatchQueue.global().async {
    if readLine() != nil {DispatchQueue.main.async {capture.finish()}}
    else {exit(0)}
}
RunLoop.main.run()
