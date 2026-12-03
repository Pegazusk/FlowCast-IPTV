(function () {
    var datos = window.CARGADOR;
    var local = window.MANIFIESTO_LOCAL;
    var esperaMilisegundos = 8000;
    var claveLocal = "flowcast-cargador-local";

    function leerMarca() {
        try {
            var marca = sessionStorage.getItem(claveLocal);
            sessionStorage.removeItem(claveLocal);
            return marca === "1";
        } catch (error) {
            return false;
        }
    }

    function usarCopiaLocal() {
        try {
            sessionStorage.setItem(claveLocal, "1");
            location.reload();
        } catch (error) {
            arrancar(local, "");
        }
    }

    function pedirManifiesto(listo, fallo) {
        var peticion = new XMLHttpRequest();
        var terminado = false;
        function fallar() {
            if (!terminado) {
                terminado = true;
                fallo();
            }
        }
        peticion.open("GET", datos.servidor + "/tv/" + datos.plataforma + "/manifest.json?t=" + Date.now(), true);
        peticion.timeout = esperaMilisegundos;
        peticion.onload = function () {
            if (terminado) {
                return;
            }
            var manifiesto = null;
            try {
                manifiesto = peticion.status === 200 ? JSON.parse(peticion.responseText) : null;
            } catch (error) {
                manifiesto = null;
            }
            if (!manifiesto || !manifiesto.version || manifiesto.cargadorMinimo > datos.version) {
                fallar();
                return;
            }
            terminado = true;
            listo(manifiesto);
        };
        peticion.onerror = fallar;
        peticion.ontimeout = fallar;
        setTimeout(fallar, esperaMilisegundos + 1000);
        peticion.send();
    }

    function aplicarAjustes() {
        if (typeof configuracion === "undefined") {
            return;
        }
        for (var clave in datos.ajustes) {
            configuracion[clave] = datos.ajustes[clave];
        }
    }

    function cargarScripts(lista, indice, remoto) {
        if (indice >= lista.length) {
            return;
        }
        var guion = document.createElement("script");
        guion.src = lista[indice];
        guion.onload = function () {
            if (lista[indice] === "js/configuracion.js") {
                aplicarAjustes();
            }
            cargarScripts(lista, indice + 1, remoto);
        };
        guion.onerror = function () {
            if (remoto) {
                usarCopiaLocal();
            }
        };
        document.body.appendChild(guion);
    }

    function arrancar(manifiesto, base) {
        datos.origen = base ? "servidor" : "local";
        datos.versionApp = manifiesto.versionApp;
        if (base) {
            var elementoBase = document.createElement("base");
            elementoBase.href = base;
            document.head.insertBefore(elementoBase, document.head.firstChild);
        }
        for (var i = 0; i < manifiesto.css.length; i++) {
            var estilo = document.createElement("link");
            estilo.rel = "stylesheet";
            estilo.href = manifiesto.css[i];
            document.head.appendChild(estilo);
        }
        document.body.insertAdjacentHTML("beforeend", manifiesto.html);
        cargarScripts(manifiesto.js, 0, !!base);
    }

    if (leerMarca()) {
        arrancar(local, "");
        return;
    }
    pedirManifiesto(function (manifiesto) {
        arrancar(manifiesto, datos.servidor + "/tv/" + datos.plataforma + "/" + manifiesto.version + "/");
    }, function () {
        arrancar(local, "");
    });
})();
