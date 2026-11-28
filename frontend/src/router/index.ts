import { createRouter, createWebHistory } from 'vue-router'

import EquipmentReturnView from '@/views/EquipmentReturnView.vue'
import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 固定路径须在动态模块路径之前注册，避免被 /:moduleKey 抢先匹配。
    { path: '/equipment-return', name: 'equipment-return', component: EquipmentReturnView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
