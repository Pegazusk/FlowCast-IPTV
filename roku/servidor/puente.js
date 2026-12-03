(() => {
    if (window !== window.top || location.pathname !== "/roku/interfaz/") return;
    let revision = 1;
    let salir = false;
    let apertura = 0;
    let video = null;
    let oyentes = {};
    let telemetria = {};
    let entrada = null;
    let numeroEntrada = 0;
    const documento = crypto.randomUUID();
    const cambiar = () => { revision++; };
    const elemento = () => document.getElementById("video-tele");

    new MutationObserver(cambiar).observe(document, {
        subtree: true, attributes: true, childList: true, characterData: true
    });
    for (const nombre of ["load", "input", "focusin", "focusout", "transitionend", "animationend"]) {
        document.addEventListener(nombre, cambiar, true);
    }
    window.close = () => { salir = true; };
    function avisar(nombre, valor) {
        if (typeof oyentes[nombre] === "function") oyentes[nombre](valor);
    }
    function detener() {
        video = null;
        telemetria = {};
        oyentes = {};
        document.documentElement.classList.remove("roku-reproduciendo");
        elemento()?.classList.add("oculta");
        cambiar();
    }
    function abrir(url, eventos, segundo) {
        const destino = new URL(url);
        if (!["https:", "http:"].includes(destino.protocol)) throw Error("Dirección de video inválida");
        oyentes = eventos || {};
        telemetria = {};
        video = {
            id: documento + "-" + (++apertura), url: destino.href,
            vivo: /\/live\/|\.m3u8(?:\?|$)/i.test(url),
            inicio: Math.max(0, Number(segundo) || 0), pausa: false,
            salto: null, pistaAudio: null, pistaTexto: null, cambio: 0
        };
        if (!document.getElementById("roku-plano-video")) {
            const estilo = document.createElement("style");
            estilo.id = "roku-plano-video";
            estilo.textContent = "html.roku-reproduciendo,html.roku-reproduciendo body{background:transparent!important} html.roku-reproduciendo #video-tele{visibility:hidden!important}";
            document.head.appendChild(estilo);
        }
        document.documentElement.classList.add("roku-reproduciendo");
        elemento().classList.remove("oculta");
        pantallaCompleta();
        avisar("alCargar", true);
        cambiar();
    }
    function recibir(datos) {
        if (!video || datos?.id !== video.id) return;
        const antes = telemetria;
        telemetria = datos;
        if (datos.estado !== antes.estado) {
            if (["playing", "paused", "buffering"].includes(datos.estado)) avisar("alCargar", datos.estado === "buffering");
            if (datos.estado === "finished") avisar("alTerminar");
            if (datos.estado === "error") avisar("alFallar", Error(datos.error || "El reproductor de Roku no pudo abrir la señal"));
        }
        if (datos.segundo !== antes.segundo && datos.segundo >= 0) avisar("alAvanzar", datos.segundo);
    }
    function irA(segundo) {
        if (video) {
            video.salto = {id: ++video.cambio, segundo: Math.max(0, segundo)};
            cambiar();
        }
    }
    function pantallaCompleta() {
        const el = elemento();
        for (const prop of ["left","top","width","height"]) el.style.removeProperty(prop);
    }
    function pistas(tipo) {
        const lista = tipo === "AUDIO" ? telemetria.audios : telemetria.textos;
        return (lista || []).map((p, indice) => ({indice, idioma: p.idioma || p.id}));
    }
    const reproductor = {
        disponible: () => true, abrir, detener,
        estado: () => !video ? "NONE" : telemetria.estado === "paused" ? "PAUSED" : telemetria.estado === "playing" ? "PLAYING" : "IDLE",
        pistasListas: () => ["playing", "paused"].includes(telemetria.estado),
        posicion: () => telemetria.segundo || 0,
        duracion: () => telemetria.duracion || 0,
        irA, adelantar: segundos => irA(reproductor.posicion() + segundos),
        retroceder: segundos => irA(reproductor.posicion() - segundos),
        alternar() { if (video) { video.pausa = !video.pausa; cambiar(); } return reproductor.estado(); },
        pistas, pistaActual(tipo) {
            const lista = tipo === "AUDIO" ? telemetria.audios : telemetria.textos;
            return (lista || []).findIndex(p => p.id === (tipo === "AUDIO" ? telemetria.audio : telemetria.texto));
        },
        elegirPista(tipo, indice) {
            if (video && tipo === "AUDIO" && telemetria.audios?.[indice]) video.pistaAudio = telemetria.audios[indice].id;
        },
        elegirSubtitulo(indice) {
            if (video) video.pistaTexto = telemetria.textos?.[indice]?.id || "";
        },
        velocidades: () => [], velocidad: () => 1, pantallaCompleta,
        ventana(x,y,ancho,alto) {
            Object.assign(elemento().style, {left:x+"px",top:y+"px",width:ancho+"px",height:alto+"px"});
        }
    };
    function campoActual() {
        const el = document.activeElement;
        if (!el || !el.matches("textarea,input:not([type=file]):not([type=hidden]):not([type=button])")) {
            entrada = null;
            return null;
        }
        if (el !== entrada?.el) entrada = {el, id: documento + "-" + (++numeroEntrada)};
        const secreto = el.type === "password";
        return {id:entrada.id, secreto, valor:secreto ? "" : el.value,
            titulo: el.placeholder || el.getAttribute("aria-label") || (secreto ? "Contraseña" : el.id.includes("usuario") ? "Usuario" : "Escribe el texto")};
    }
    function escribir(datos) {
        if (campoActual()?.id !== datos.id) return false;
        if (!datos.cancelar) {
            const el = entrada.el;
            el.value = el.maxLength >= 0 ? datos.texto.slice(0, el.maxLength) : datos.texto;
            el.dispatchEvent(new Event("input", {bubbles:true}));
        }
        return true;
    }
    function estado() {
        let medio = null;
        if (video) {
            const r = elemento().getBoundingClientRect();
            const rect = [r.x,r.y,r.width,r.height].map(n => Math.round(n * 2 / 3));
            medio = {...video, rect};
        }
        return {revision:documento + ":" + revision, campo:campoActual(), video:medio, salir,
            version: document.querySelector("base")?.href.split("/").filter(Boolean).pop() || "",
            versionApp: window.CARGADOR?.versionApp || ""};
    }
    window.flowcastRoku = {reproductor, recibir, escribir, estado};
})();
