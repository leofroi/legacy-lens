<%@ Language="VBScript" %>
<!--#include file="inc_db.asp"-->
<html>
<body>
<%
Dim total
total = 0

'## Returns the discount for a wholesale customer.
'## pct is a percentage between 0 and 100.
Function GetDiscount(customerId, ByVal pct)
	If pct > 50 Then Exit Function
	GetDiscount = pct / 100
End Function

Private Sub WriteRow(name, _
                     amount)
	Response.Write "<tr><td>" & name & "</td>"
	Response.Write "<td>End Sub</td></tr>" ' the string above must not close the Sub
End Sub
%>
<table>
<% For Each row In rows %>
	<tr><td><%= row("name") %></td></tr>
<% Next %>
</table>
<%
Sub Footer() : Response.Write "bye" : End Sub
Rem Sub NotAProcedure()
Public Property Get Version()
	Version = "1.0"
End Property
%>
</body>
</html>
