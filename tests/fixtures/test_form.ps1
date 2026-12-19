# Throwaway test window for hallflame's desktop tests. Writes its final state as JSON on close.
param([string]$Out, [string]$Title = "hallflame-test-form")
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$f = New-Object Windows.Forms.Form
$f.Text = $Title; $f.Width = 520; $f.Height = 440; $f.StartPosition = "CenterScreen"; $f.TopMost = $true
$lbl = New-Object Windows.Forms.Label; $lbl.Text = "Name:"; $lbl.Left = 10; $lbl.Top = 14; $lbl.Width = 50
$tb = New-Object Windows.Forms.TextBox; $tb.Left = 70; $tb.Top = 10; $tb.Width = 400; $tb.AccessibleName = "Name"
$lb = New-Object Windows.Forms.ListBox; $lb.Left = 10; $lb.Top = 45; $lb.Width = 460; $lb.Height = 250; $lb.AccessibleName = "Items"
1..200 | ForEach-Object { [void]$lb.Items.Add("Item $_") }
$st = New-Object Windows.Forms.Label; $st.Left = 200; $st.Top = 315; $st.Width = 280; $st.Text = "not saved"; $st.AccessibleName = "Status"
$btn = New-Object Windows.Forms.Button; $btn.Text = "Save"; $btn.Left = 10; $btn.Top = 310
$btn.Add_Click({ $st.Text = "saved" })
$cancel = New-Object Windows.Forms.Button; $cancel.Text = "Cancel"; $cancel.Left = 100; $cancel.Top = 310
$f.Controls.AddRange(@($lbl, $tb, $lb, $st, $btn, $cancel))
$f.Add_FormClosing({
  @{ name = $tb.Text; selected = "$($lb.SelectedItem)"; status = $st.Text } |
    ConvertTo-Json | Set-Content -Encoding utf8 $Out
})
[void]$f.ShowDialog()
