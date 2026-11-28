import Dashboard from './components/Dashboard'
import MarshalPortal from './components/MarshalPortal'

function App() {
  return (
    new URLSearchParams(window.location.search).get('mode') === 'marshal' ? <MarshalPortal /> : <Dashboard />
  )
}

export default App
