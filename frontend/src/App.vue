<template>
  <div class="app-shell">
    <header class="site-header">
      <RouterLink to="/workspace" class="brand" aria-label="智能投研工作台首页">
        <span class="brand__mark" aria-hidden="true">研</span>
        <span>
          <strong>智能投研工作台</strong>
          <small>多智能体投研协作平台</small>
        </span>
      </RouterLink>
      <nav class="site-nav" aria-label="主导航">
        <RouterLink to="/workspace">研究工作台</RouterLink>
        <RouterLink to="/reports">研究报告</RouterLink>
        <RouterLink to="/settings">系统设置</RouterLink>
      </nav>
    </header>
    <main class="page-shell">
      <RouterView />
    </main>
    <footer class="site-footer">
      <span>单股多智能体研究 · 六阶段协作流水线</span>
      <span>研究内容用于辅助分析，不构成投资建议。</span>
    </footer>
  </div>
</template>
