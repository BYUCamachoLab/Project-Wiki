from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, SubmitField, SelectField
from wtforms.validators import DataRequired, Length


class ApiTokenForm(FlaskForm):
    label = StringField(
        'Label',
        validators=[DataRequired('Give the token a name, e.g. "laptop - Claude Code".'),
                    Length(max=100)]
    )
    scope = SelectField(
        'Access',
        choices=[('read', 'Read only (search and read pages)'),
                 ('write', 'Read and write (create and edit pages)')],
        default='read'
    )
    expires_days = SelectField(
        'Expires',
        choices=[('30', 'In 30 days'), ('90', 'In 90 days'),
                 ('365', 'In 1 year'), ('0', 'Never')],
        default='365'
    )
    submit = SubmitField('Create token')


class RevokeTokenForm(FlaskForm):
    submit = SubmitField('Revoke')


class LoginForm(FlaskForm):
    username = StringField(
        'Username',
        validators=[DataRequired('Please enter your username.')]
    )
    password = PasswordField(
        'Password',
        validators=[DataRequired('Please enter your password.')]
    )
    remember_me = BooleanField('Remember me')
    submit = SubmitField('Log In')
    

class ChangePwdForm(FlaskForm):
    old_password = PasswordField(
        'Old Password',
        validators=[DataRequired('Please enter old password.')]
    )
    new_password = PasswordField(
        'New Password',
        validators=[DataRequired('Please enter new password.')]
    )
    confirm_password = PasswordField(
        'Confirm Password',
        validators=[DataRequired('Please enter new password again.')]
    )
    submit = SubmitField('Submit')
