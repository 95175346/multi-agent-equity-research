// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { configRequest } from '../api/research'
import PromptManager from './PromptManager.vue'

vi.mock('../api/research', () => ({ configRequest: vi.fn() }))

it('loads only on unlock, publishes against the pinned revision and clears on lock', async () => {
  const view = mount(PromptManager)
  const api = vi.mocked(configRequest)
  const catalog = { revision: 'v1', history: ['v1'], templates: { role: { system_prompt: 'initial' } } }
  api.mockResolvedValueOnce(catalog).mockResolvedValueOnce({ revision: 'v2' })
    .mockResolvedValueOnce({ ...catalog, revision: 'v2', history: ['v1', 'v2'] })
  expect(api).not.toHaveBeenCalled()
  await view.get('input').setValue('unit-test')
  await view.get('form').trigger('submit')
  await flushPromises()
  expect(view.get('textarea').element.value).toBe('initial')
  await view.get('textarea').setValue('edited')
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  await view.get('.button--primary').trigger('click')
  await flushPromises()
  expect(JSON.parse(String(api.mock.calls[1][1]?.body))).toMatchObject({ expected: 'v1', text: 'edited' })
  expect(view.text()).toContain('v2')
  await view.get('.row button').trigger('click')
  expect(view.get('input').element.value).toBe('')
  expect(view.find('textarea').exists()).toBe(false)
  confirm.mockRestore()
})
