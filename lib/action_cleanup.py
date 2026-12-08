"""Shared manual cleanup resolution; authority and audit stay under the action lock."""
import cockpit_actions


def resolve(args, item, request):
    choice, answer = request.get('choice'), request.get('answer', '')
    labels = dict(withdraw='Withdrawn', done='Reported done', result='User result')
    if choice not in labels or not isinstance(answer, str) or (choice == 'result' and not answer.strip()):
        raise cockpit_actions.CleanupError('invalid', 'Choose Withdraw, Report done or a nonempty Free-form result')
    result = cockpit_actions.command(dict(op='resolve', origin=item['origin'], id=item['id'],
        workspace=args.workspace, revision=request.get('revision'), cleanup=dict(choice=choice, answer=answer),
        resolution=labels[choice] + (': ' + answer if answer.strip() else '') +
        ' (manual cleanup; owner review required; no authorization or task completion)'))
    return dict(ok=True, item=result)
