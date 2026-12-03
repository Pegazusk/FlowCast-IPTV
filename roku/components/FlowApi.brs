sub init()
    m.top.functionName = "execute"
end sub

sub execute()
    req = m.top.request
    cfg = ParseJson(ReadAsciiFile("pkg:/dispositivo.json"))
    result = {code:0}
    if cfg = invalid
        m.top.result = result
        return
    end if
    if req.soltar <> invalid
        for each archivo in req.soltar
            if left(archivo,14) = "tmp:/flowcast-" then DeleteFile(archivo)
        end for
    end if
    http = CreateObject("roUrlTransfer")
    port = CreateObject("roMessagePort")
    http.SetMessagePort(port)
    http.SetCertificatesFile("common:/certs/ca-bundle.crt")
    http.InitClientCertificates()
    http.SetUrl(cfg.origen + "/roku/" + req.ruta)
    http.AddHeader("Content-Type","application/json")
    http.AddHeader("Authorization","Bearer " + cfg.clave)
    http.EnableEncodings(true)
    if http.AsyncPostFromString(FormatJson(req.datos))
        event = wait(30000,port)
        if type(event) = "roUrlEvent"
            result.code = event.GetResponseCode()
            if result.code = 200
                data = ParseJson(event.GetString())
                if data <> invalid
                    if data.imagen <> invalid
                        bytes = CreateObject("roByteArray")
                        bytes.FromBase64String(data.imagen)
                        ext = ".jpg"
                        if data.formato = "png" then ext = ".png"
                        ruta = "tmp:/flowcast-" + data.huella + ext
                        if bytes.WriteFile(ruta) then data.archivo = ruta
                        data.delete("imagen")
                    end if
                    result.data = data
                end if
            end if
        else
            http.AsyncCancel()
        end if
    end if
    m.top.result = result
end sub
