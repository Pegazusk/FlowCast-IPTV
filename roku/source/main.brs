sub Main()
    screen = CreateObject("roSGScreen")
    port = CreateObject("roMessagePort")
    screen.SetMessagePort(port)
    scene = screen.CreateScene("FlowScene")
    scene.observeField("salir",port)
    screen.Show()
    while true
        msg = wait(0,port)
        if type(msg) = "roSGScreenEvent"
            if msg.IsScreenClosed() then return
        else if type(msg) = "roSGNodeEvent"
            if msg.GetField() = "salir" and msg.GetData() = true then return
        end if
    end while
end sub
