/* Machine registry dashboard, separate from the Explorer. */
(() => {
  'use strict';
  let dialog;

  function open() {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.id = 'dashboardScreen';
      dialog.className = 'dashboard-screen';
      dialog.setAttribute('aria-labelledby', 'dashboardTitle');
      dialog.innerHTML = `<header class="dashboard-head">
        <h1 id="dashboardTitle">Dashboard</h1>
        <form method="dialog"><button class="btn" autofocus>Close</button></form>
      </header>`;
      document.body.append(dialog);
    }
    if (!dialog.open) dialog.showModal();
  }

  window.LanternDashboard = { open };
})();
