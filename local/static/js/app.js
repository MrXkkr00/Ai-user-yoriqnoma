// Rows of roles in the project form: add one, remove one. Nothing else needs JavaScript
// beyond htmx.
document.addEventListener('click', (event) => {
  const add = event.target.closest('[data-add-row]');
  if (add) {
    const list = document.getElementById('account-rows');
    const row = document.getElementById('account-row').content.cloneNode(true);
    list.append(row);
    list.lastElementChild.querySelector('input').focus();
    return;
  }
  const remove = event.target.closest('[data-remove-row]');
  if (remove) remove.closest('.account-row').remove();
  // a menu closes when something else is clicked
  document.querySelectorAll('details.menu[open]').forEach((menu) => {
    if (!menu.contains(event.target)) menu.open = false;
  });
});
function toEnd(root) {
  root.querySelectorAll('.chat-list').forEach((list) => { list.scrollTop = list.scrollHeight; });
}
document.addEventListener('htmx:afterSettle', () => toEnd(document));
document.addEventListener('DOMContentLoaded', () => toEnd(document));
// Enter sends the request, Shift+Enter makes a new line
document.addEventListener('keydown', (event) => {
  if (event.key !== 'Enter' || event.shiftKey || !event.target.matches('.chat-form textarea')) return;
  event.preventDefault();
  event.target.form.requestSubmit();
});
