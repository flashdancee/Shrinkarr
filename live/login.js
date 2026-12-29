'use strict'
const form=document.querySelector('form'),help=document.querySelector('#help')
async function init(){
 const {setup,signedIn}=await (await fetch('/api/session')).json()
 if(signedIn)return location.replace('/'+location.hash)
 const {code,password,confirm}=form.elements
 const submit=form.querySelector('button'),error=form.querySelector('[role=alert]')
 help.textContent='Enter the administrator password for this coordinator.'
 if(setup){
  document.title='Set up · Shrinkarr'
  document.querySelector('h1').textContent='Create administrator'
  help.textContent='Use the code on your coordinator, then choose a password of at least 4 characters.'
  document.querySelector('#prompt').textContent='New password'
  document.querySelector('#enroll').hidden=document.querySelector('#repeat').hidden=false
  code.required=confirm.required=true
  password.autocomplete='new-password'
  password.minLength=4
  submit.textContent='Create account'
 }
 form.hidden=false
 ;(setup?code:password).focus()
 form.onsubmit=async e=>{
  e.preventDefault()
  if(setup&&password.value!==confirm.value){error.textContent='Passwords do not match.';return}
  submit.disabled=true
  try{
   const body=setup?{action:'setup',code:code.value,newPassword:password.value}:{action:'login',password:password.value}
   const res=await fetch('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
   if(!res.ok){
    let msg='Unable to sign in.'
    try{msg=(await res.json()).error||msg}catch{}
    error.textContent=msg
    return
   }
   location.reload()
  }catch{error.textContent='Unable to reach the coordinator.'}
  finally{submit.disabled=false}
 }
}
init().catch(()=>help.textContent='Unable to reach the coordinator. Reload to try again.')
