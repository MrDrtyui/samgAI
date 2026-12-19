// GUI entrypoint for the private embeddable Windows Python distribution.
package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

func main() {
	exe, err := os.Executable()
	if err != nil {
		os.Exit(2)
	}
	base := filepath.Dir(exe)
	args := append([]string{"-IB", "-X", "utf8", "windows_entry.py"}, os.Args[1:]...)
	if len(os.Args) == 1 {
		args = append(args, "--demo")
	}
	cmd := exec.Command(filepath.Join(base, "runtime", "python.exe"), args...)
	cmd.Dir = base
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000}
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err = cmd.Run(); err != nil {
		if exit, ok := err.(*exec.ExitError); ok && exit.ExitCode() == 73 {
			os.Exit(73) // windows_entry.py already displayed the prerequisite error.
		}
		if len(os.Args) == 1 || os.Args[1] == "--self-check" {
			title, _ := syscall.UTF16PtrFromString("Samgai")
			message, _ := syscall.UTF16PtrFromString("Іске қосу қатесі. Жинақты тексеріңіз. / Ошибка запуска. Проверьте комплект и WebView2.")
			syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(message)), uintptr(unsafe.Pointer(title)), 16)
		}
		os.Exit(1)
	}
}
