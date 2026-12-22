#Requires AutoHotkey v2.0
#SingleInstance Off
#NoTrayIcon
KeyHistory(0)

; DeskBuddy owns the child process and reads only these two fixed messages.
parentPID := Integer(A_Args[1])
SetTimer(CheckParent, 1000)
CheckParent() {
    if !ProcessExist(parentPID)
        ExitApp()
}
FileAppend("ready`n", "*")

$^!p:: {
    FileAppend("compose`n", "*")
    target := "DeskBuddy · 记日程 ahk_pid " parentPID
    if hwnd := WinWait(target, , 1.5) {
        try WinActivate("ahk_id " hwnd)
    }
    KeyWait("p")
}
