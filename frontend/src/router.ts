import { createRouter, createWebHistory } from 'vue-router'
import ResearchWorkbench from './views/ResearchWorkbench.vue'
import ResearchReports from './views/ResearchReports.vue'
import SystemSettings from './views/SystemSettings.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/workspace' },
    { path: '/workspace', name: 'workspace', component: ResearchWorkbench },
    { path: '/reports', name: 'reports', component: ResearchReports },
    { path: '/settings', name: 'settings', component: SystemSettings },
    { path: '/:pathMatch(.*)*', redirect: '/workspace' },
  ],
})
