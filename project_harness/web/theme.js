/* 在首次绘制前确定主题，避免先闪一下另一种配色。
 *
 * 用户选过的主题存在数据库里，由本地服务在返回这个页面时填进 <html data-theme="…">。
 * 为空表示用户没有选过，跟随系统。
 */
(function () {
  var root = document.documentElement;
  if (root.dataset.theme === 'dark' || root.dataset.theme === 'light') return;
  root.dataset.theme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
})();
