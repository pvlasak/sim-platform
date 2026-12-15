// stores/jobs.js

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { fetchModels, fetchModel, commitModel as apiCommitModel, 
         startCheck as apiStartCheck,
         uploadModelRevision as apiUploadModelRevision,
} from '@/api/models.js'
import { fetchJobs,   startJob   as apiStartJob    } from '@/api/jobs.js'

export const useJobStore = defineStore('jobs', () => {

  // ── State ──────────────────────────────────────────────────────
  const models  = ref([])
  const jobs    = ref([])
  const loading = ref(false)
  const error   = ref(null)

  // ── Computed ───────────────────────────────────────────────────
  const runningCount   = computed(() => jobs.value.filter(j => j.status === 'RUNNING').length)
  const completedCount = computed(() => jobs.value.filter(j => j.status === 'ARCHIVED').length)

  // ── Load from backend ──────────────────────────────────────────
  async function loadAll() {
    try {
      loading.value = true
      error.value   = null
      const [m, j] = await Promise.all([fetchModels(), fetchJobs()])
      models.value  = m
      jobs.value    = j
    } catch (e) {
      error.value = e.message
      console.error('Failed to load data:', e)
    } finally {
      loading.value = false
    }
  }

  async function refreshJobs() {
    try { jobs.value = await fetchJobs() } catch (e) { console.error(e) }
  }
  

  // ── Commit model ───────────────────────────────────────────────
  // payload must now include the raw File object from the drop zone:
  // {
  //   file:      File object   ← the actual .key / .zip file
  //   project:   string
  //   commitMsg: string
  // }
  async function commitModel(payload) {
    try {
      const newModel = await apiCommitModel({
        file:         payload.file,        // File object — sent as multipart
        project:      payload.project,
        description:  payload.description,
        commitMsg:    payload.commitMsg,
        committedBy:  'P.Vlasak',       // later: from auth session
      })
      models.value.unshift(newModel)
      return newModel
    } catch (e) {
      error.value = e.message
      throw e
    }
  }

  // ── Start job ──────────────────────────────────────────────────
  async function startJob(payload) {
    try {
      const newJob = await apiStartJob({
        projectName: payload.projectName,
        modelId:    payload.modelId,
        revisionId: payload.revisionId,
        loadcase:  payload.loadcase,
        jobName: payload.jobName,
        solver:      payload.solver,
        instance:    payload.instance,
        nodes:       payload.nodes,
        maxRuntimeMinutes: payload.maxRuntimeMinutes,
        startedBy:  payload.startedBy,
      })
      jobs.value.unshift(newJob)
      return newJob
    } catch (e) {
      error.value = e.message
      throw e
    }
  }

  async function startCheck({ modelId, revisionId }) {
  try {
    const result = await apiStartCheck(modelId, revisionId)
    models.value = await fetchModels()
    return result
  } catch (e) {
    error.value = e.message
    throw e
  }
}

async function refreshModel(modelId) {
  const updated = await fetchModel(modelId)
  const index = models.value.findIndex(model => model.id === updated.id)

  if (index === -1) {
    models.value.unshift(updated)
  } else {
    models.value[index] = updated
  }

  return updated
}

async function uploadModelRevision({ modelId, file, commitMsg }) {
  try {
    const updated = await apiUploadModelRevision(modelId, {
      file,
      commitMsg,
      committedBy: 'P.Vlasak',
    })

    const index = models.value.findIndex(model => model.id === updated.id)
    if (index === -1) {
      models.value.unshift(updated)
    } else {
      models.value[index] = updated
    }

    return updated
  } catch (e) {
    error.value = e.message
    throw e
  }
}

  return {
    models, jobs, loading, error,
    runningCount, completedCount,
    loadAll, commitModel, startJob, startCheck,
    refreshModel, uploadModelRevision, refreshJobs,
  }
})
