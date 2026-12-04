/* Solicitud de presupuesto: muestra solo los valores tecnicos que corresponden
   a la familia del modelo elegido (por ejemplo, un monofasico no ofrece el
   grupo de conexion Dyn11). Es una ayuda: el servidor vuelve a validar. */
(function () {
  const fuente = document.getElementById("familias-por-valor");
  const modelo = document.getElementById("id_modelo");
  if (!fuente || !modelo) return;
  const datos = JSON.parse(fuente.textContent);

  function aplicar() {
    const familia = datos.modelos[modelo.value];
    Object.entries(datos.campos).forEach(([campo, restringidos]) => {
      const lista = document.getElementById("id_" + campo);
      if (!lista) return;
      Array.from(lista.options).forEach((op) => {
        const familias = restringidos[op.value];
        // Sin modelo de referencia no se conoce la familia: se ofrece todo
        const ok = !familias || familia === undefined || familias.includes(familia);
        op.hidden = !ok;
        op.disabled = !ok;
        if (!ok && op.selected) lista.value = "";
      });
    });
  }

  modelo.addEventListener("change", aplicar);
  aplicar();
})();
