sub init()
    m.top.backgroundURI = ""
    m.top.backgroundColor = "0x141414FF"
    m.timer = m.top.findNode("pulso")
    m.timer.observeField("fire","enviar")
    m.video = m.top.findNode("video")
    m.frente = m.top.findNode("vistaA")
    m.fondo = m.top.findNode("vistaB")
    m.frente.observeField("loadStatus","textura")
    m.fondo.observeField("loadStatus","textura")
    m.aviso = m.top.findNode("aviso")
    info = CreateObject("roDeviceInfo")
    m.sesion = info.GetRandomUUID()
    m.modelo = info.GetModelDisplayName()
    m.secuencia = 0
    m.abierto = false
    m.teclas = []
    m.soltar = []
    m.huella = ""
    m.campoId = ""
    m.videoId = ""
    m.rapido = 0
    m.top.setFocus(true)
    enviar()
end sub

sub proximo(segundos)
    m.timer.control = "stop"
    m.timer.duration = segundos
    m.timer.control = "start"
end sub

sub enviar()
    if m.task <> invalid then return
    if m.pendiente = invalid
        if not m.abierto
            m.pendiente = {ruta:"abrir", datos:{sesion:m.sesion, modelo:m.modelo, protocolo:1}}
        else
            m.secuencia++
            datos = {sesion:m.sesion, secuencia:m.secuencia, imagen:m.huella, teclas:m.teclas}
            m.teclas = []
            if m.entrada <> invalid
                datos.entrada = m.entrada
                m.entrada = invalid
            end if
            if m.videoId <> "" then datos.video = telemetria()
            m.pendiente = {ruta:"intercambio",datos:datos}
        end if
    end if
    m.pendiente.soltar = m.soltar
    m.soltar = []
    m.task = CreateObject("roSGNode","FlowApi")
    m.task.request = m.pendiente
    m.task.observeField("result","recibir")
    m.task.control = "run"
end sub

sub recibir(event)
    r = event.getData()
    m.task.unobserveField("result")
    m.task = invalid
    if r.code <> 200 or r.data = invalid
        m.aviso.visible = true
        m.aviso.text = "Reconectando con FlowCast…"
        if r.code = 401 then m.aviso.text = "Este cascarón no está vinculado al servidor."
        if r.code = 426 then m.aviso.text = "FlowCast necesita actualizar el cascarón Roku."
        if r.code = 409 or r.code = 422
            m.abierto = false
            m.pendiente = invalid
            m.teclas = []
            m.entrada = invalid
            m.campoId = ""
            m.huella = ""
            if m.top.dialog <> invalid then m.top.dialog.close = true
            detener()
        end if
        proximo(3)
        return
    end if
    m.abierto = true
    m.pendiente = invalid
    datos = r.data
    if datos.espera = true
        proximo(0.3)
        return
    end if
    if datos.salir = true
        m.top.salir = true
        return
    end if
    m.aviso.visible = false
    if datos.archivo <> invalid
        if datos.archivo <> m.frente.uri and datos.archivo <> m.fondo.uri
            m.huellaCarga = datos.huella
            m.fondo.uri = datos.archivo
        end if
    end if
    m.versionApp = datos.versionApp
    aplicarVideo(datos.video)
    if datos.campo <> invalid
        if datos.campo.id <> m.campoId then teclado(datos.campo)
    else
        m.campoId = ""
    end if
    if m.teclas.count() > 0 or m.entrada <> invalid
        enviar()
    else if m.rapido > 0
        m.rapido--
        proximo(0.18)
    else
        proximo(0.85)
    end if
end sub

sub textura(event)
    nodo = event.getRoSGNode()
    if not nodo.isSameNode(m.fondo) then return
    if nodo.loadStatus = "failed"
        m.huella = ""
        if nodo.uri <> "" then m.soltar.push(nodo.uri)
        nodo.uri = ""
    else if nodo.loadStatus = "ready" and nodo.uri <> ""
        anterior = m.frente
        m.frente = m.fondo
        m.fondo = anterior
        m.frente.visible = true
        m.fondo.visible = false
        if m.fondo.uri <> "" and m.fondo.uri <> m.frente.uri then m.soltar.push(m.fondo.uri)
        m.fondo.uri = ""
        m.huella = m.huellaCarga
        if m.inicioConfirmado <> true
            m.inicioConfirmado = true
            print "FlowCast Roku: interfaz web visible "; m.versionApp
        end if
    end if
end sub

sub teclado(campo)
    dlg = CreateObject("roSGNode","KeyboardDialog")
    dlg.title = campo.titulo
    dlg.text = campo.valor
    dlg.buttons = ["Continuar","Cancelar"]
    dlg.keyboard.textEditBox.secureMode = campo.secreto
    dlg.observeField("buttonSelected","aceptarTexto")
    dlg.observeField("wasClosed","cerrarTeclado")
    m.campoId = campo.id
    m.dialogo = dlg
    m.top.dialog = dlg
end sub

sub aceptarTexto(event)
    dlg = event.getRoSGNode()
    m.entrada = {id:m.campoId, texto:dlg.text, cancelar:event.getData() <> 0}
    m.dialogo = invalid
    dlg.close = true
    m.rapido = 3
    enviar()
end sub

sub cerrarTeclado(event)
    if m.dialogo = invalid then return
    if not event.getRoSGNode().isSameNode(m.dialogo) then return
    if event.getData() = true
        m.dialogo = invalid
        m.entrada = {id:m.campoId, texto:"", cancelar:true}
        enviar()
    end if
end sub

function pistas(datos) as object
    lista = []
    if type(datos) = "roArray"
        for each pista in datos
            if pista.Track <> invalid
                idioma = ""
                if pista.Language <> invalid then idioma = pista.Language
                lista.push({id:pista.Track.toStr(),idioma:idioma})
                if lista.count() >= 100 then exit for
            end if
        end for
    end if
    return lista
end function

function telemetria() as object
    seg = m.video.position
    total = m.video.duration
    if seg < 0 then seg = 0
    if total < 0 then total = 0
    audioActual = m.video.audioTrack
    textoActual = m.video.subtitleTrack
    if audioActual = invalid then audioActual = ""
    if textoActual = invalid then textoActual = ""
    falla = ""
    if m.video.state = "error" and m.video.errorMsg <> invalid then falla = m.video.errorMsg
    return {id:m.videoId,estado:m.video.state,segundo:seg,duracion:total,
        audios:pistas(m.video.availableAudioTracks),textos:pistas(m.video.availableSubtitleTracks),
        audio:audioActual,texto:textoActual,error:falla}
end function

function formatoDe(url as string) as string
    direccion = lcase(url)
    if instr(1,direccion,".m3u8") > 0 then return "hls"
    if instr(1,direccion,".mpd") > 0 then return "dash"
    if instr(1,direccion,".mkv") > 0 then return "mkv"
    if instr(1,direccion,".mp4") > 0 then return "mp4"
    return ""
end function

sub detener()
    if m.videoId <> ""
        m.video.control = "stop"
        m.video.visible = false
        m.video.content = invalid
        m.videoId = ""
    end if
end sub

sub aplicarVideo(v)
    if v = invalid
        detener()
        return
    end if
    if v.id <> m.videoId
        detener()
        m.videoId = v.id
        m.ultimoSalto = -1
        m.pausa = false
        content = CreateObject("roSGNode","ContentNode")
        content.url = v.url
        content.live = v.vivo
        content.streamFormat = formatoDe(v.url)
        if v.inicio > 0 then content.playStart = v.inicio
        content.httpHeaders = ["User-Agent: FlowCast/0.1"]
        m.video.content = content
        m.video.visible = true
        m.video.control = "play"
    end if
    m.video.translation = [v.rect[0],v.rect[1]]
    m.video.width = v.rect[2]
    m.video.height = v.rect[3]
    if v.pausa <> m.pausa
        if v.pausa
            m.video.control = "pause"
        else
            m.video.control = "resume"
        end if
        m.pausa = v.pausa
    end if
    if v.salto <> invalid
        if v.salto.id <> m.ultimoSalto
            m.video.seek = v.salto.segundo
            m.ultimoSalto = v.salto.id
        end if
    end if
    if v.pistaAudio <> invalid and v.pistaAudio <> m.video.audioTrack then m.video.audioTrack = v.pistaAudio
    if v.pistaTexto <> invalid and v.pistaTexto <> m.video.subtitleTrack then m.video.subtitleTrack = v.pistaTexto
end sub

function onKeyEvent(key as string, press as boolean) as boolean
    if not press then return false
    tecla = lcase(key)
    if tecla = "back" and m.aviso.visible then return false
    if not m.abierto then return false
    permitidas = {up:true,down:true,left:true,right:true,ok:true,back:true,play:true,fastforward:true,rewind:true,replay:true}
    if not permitidas.doesExist(tecla) then return false
    if m.teclas.count() < 16 then m.teclas.push(tecla)
    m.rapido = 4
    enviar()
    return true
end function
