import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import EnvironmentView from '@/views/EnvironmentView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/environment', name: 'environment', component: EnvironmentView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
