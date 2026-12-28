for (const button of document.querySelectorAll('[data-copy-page]')) {
  const target = new URL(button.dataset.copyPage, location.href);
  const label = button.textContent;
  let timer;
  button.onclick = async () => {
    if (target.pathname === location.pathname) target.hash = location.hash;
    try {
      await navigator.clipboard.writeText(target.href);
      button.textContent = 'Link copied';
      clearTimeout(timer);
      timer = setTimeout(() => { button.textContent = label; }, 2200);
    } catch {
      window.prompt('Copy this link', target.href);
    }
  };
}
