import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/',                  redirect: '/models' },
  { path: '/models',            component: () => import('@/views/ModelsView.vue') },
  { path: '/jobs',              component: () => import('@/views/JobsView.vue')   },
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

export default router
